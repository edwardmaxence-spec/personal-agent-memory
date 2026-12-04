"""Thread-isolated API transport/checkpoint utilities. No research mechanism changes."""
import json
import os
from pathlib import Path
import threading
import time
import uuid

from openai import OpenAI, APIError


def write_json(path, value):
    """Atomic where supported; keep a recovery copy on volumes forbidding replacement."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(value, ensure_ascii=False, indent=2)
    temporary = path.with_name(path.name + '.tmp.' + uuid.uuid4().hex)
    try:
        with temporary.open('x', encoding='utf-8') as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.replace(temporary, path)
        except PermissionError:
            # Existing D: worktrees sometimes allow write but forbid rename/delete.
            # One thread owns each checkpoint; the previous valid version is recoverable.
            if path.exists():
                previous = path.read_text(encoding='utf-8')
                json.loads(previous)
                with path.with_suffix(path.suffix + '.previous').open('w', encoding='utf-8') as stream:
                    stream.write(previous)
                    stream.flush()
                    os.fsync(stream.fileno())
            with path.open('w', encoding='utf-8') as stream:
                stream.write(text)
                stream.flush()
                os.fsync(stream.fileno())
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except PermissionError:
            pass  # An unused .tmp file is never treated as a saved checkpoint.


def read_json(path):
    path = Path(path)
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (ValueError, UnicodeError):
        recovery = path.with_suffix(path.suffix + '.previous')
        if not recovery.exists():
            raise RuntimeError(f'Corrupt JSON without a recovery copy: {path}') from None
        data = json.loads(recovery.read_text(encoding='utf-8'))
        print(f'RECOVERY: using previous valid checkpoint for {path.name}', flush=True)
        return data


class StateView:
    """Expose the old session runner's state API with thread-local calls/context.

    The process-wide quota counts all requests. Session api_calls must count ONLY its own
    requests, so the old run_session's before/after delta reads this local counter.
    """
    def __init__(self, runtime):
        self.runtime = runtime

    def __getitem__(self, key):
        if key == 'calls':
            return getattr(self.runtime.local, 'calls', 0)
        if key == 'context':
            return getattr(self.runtime.local, 'context', {})
        if key == 'stop':
            return self.runtime.stop_reason()
        raise KeyError(key)

    def __setitem__(self, key, value):
        if key == 'context':
            self.runtime.local.context = dict(value)
        elif key == 'stop':
            self.runtime.request_stop(value)
        else:
            raise KeyError(key)


class ParallelRuntime:
    def __init__(self, *, settings, log_path, prior_calls, max_calls, max_hours,
                 api_concurrency, request_timeout, simulator_contract):
        self.settings = settings
        self.log_path = Path(log_path)
        self.total_calls = prior_calls
        self.max_calls = max_calls
        self.deadline = time.monotonic() + max_hours * 3600
        self.started = time.monotonic()
        self.timeout = request_timeout
        self.contract = simulator_contract
        self.local = threading.local()
        self.lock = threading.RLock()
        self.log_lock = threading.Lock()
        self.slots = threading.BoundedSemaphore(api_concurrency)
        self.reason = None
        self.cooldown_until = 0.0
        self.active_requests = 0
        self.peak_requests = 0
        self.completed = 0
        self.failed = 0
        self.user_errors = []
        self.print_lock = threading.Lock()
        self.state = StateView(self)

    def request_stop(self, reason):
        if reason:
            with self.lock:
                self.reason = self.reason or str(reason)

    def stop_reason(self):
        with self.lock:
            if self.reason is None and time.monotonic() >= self.deadline:
                self.reason = 'max_hours reached'
            if self.reason is None and self.total_calls >= self.max_calls:
                self.reason = 'max_api_calls reached'
            return self.reason

    def emit(self, text):
        with self.print_lock:
            print(text, flush=True)

    def client(self):
        if not hasattr(self.local, 'client'):
            self.local.client = OpenAI(api_key=self.settings['DEEPSEEK_API_KEY'],
                                      base_url=self.settings['DEEPSEEK_API_BASE'],
                                      timeout=self.timeout, max_retries=0)
        return self.local.client

    def close_client(self):
        if hasattr(self.local, 'client'):
            self.local.client.close()
            del self.local.client

    def _wait(self):
        while True:
            if self.stop_reason():
                raise RuntimeError('Run stopped: ' + self.stop_reason())
            with self.lock:
                remaining = self.cooldown_until - time.monotonic()
            if remaining <= 0:
                return
            time.sleep(min(remaining, 0.25))

    def adapter(self, role):
        def complete(*, model=None, messages=None, num_retries=None, **kwargs):
            while not self.slots.acquire(timeout=0.25):
                if self.stop_reason():
                    raise RuntimeError('Run stopped: ' + self.stop_reason())
            row = None
            active = False
            tick = time.monotonic()
            try:
                self._wait()
                with self.lock:
                    if self.stop_reason():
                        raise RuntimeError('Run stopped: ' + self.stop_reason())
                    self.total_calls += 1
                    number = self.total_calls
                    self.active_requests += 1
                    active = True
                    self.peak_requests = max(self.peak_requests, self.active_requests)
                self.local.calls = getattr(self.local, 'calls', 0) + 1
                prepared = [dict(message) for message in messages]
                if role == 'simulated_user':
                    prepared[-1]['content'] += self.contract
                row = {'call': number, 'role': role,
                       **getattr(self.local, 'context', {}), 'messages': prepared,
                       'request_max_tokens': kwargs.get('max_tokens', 1024)}
                response = self.client().chat.completions.create(
                    model=self.settings['DEEPSEEK_MODEL'], messages=prepared,
                    temperature=kwargs.get('temperature', 1.0),
                    max_tokens=kwargs.get('max_tokens', 1024),
                    extra_body={'thinking': {'type': 'disabled'}},
                    **({'response_format': {'type': 'json_object'}}
                       if role in {'simulated_user', 'judge'} else {}))
                content = response.choices[0].message.content
                row.update(reported_model=response.model, response=content,
                           finish_reason=response.choices[0].finish_reason,
                           usage=response.usage.model_dump() if response.usage else {})
                if role == 'simulated_user':
                    try:
                        payload = json.loads(content)
                        if not isinstance(payload, dict) or not all(field in payload for field in
                                ('reasoning', 'draft_answer', 'should_terminate', 'response')):
                            raise ValueError()
                    except (ValueError, TypeError):
                        row['error'] = 'SimulatorProtocol'
                        raise RuntimeError('Simulator output protocol failed') from None
                return response
            except APIError as caught:
                if row is not None:
                    row['error'] = type(caught).__name__
                    row['http_status'] = getattr(caught, 'status_code', None)
                    if row['http_status'] == 429:
                        # Do not retry this API call. Delay later requests, shared by workers.
                        try:
                            wait = float(caught.response.headers.get('retry-after', '5'))
                        except (AttributeError, ValueError, TypeError):
                            wait = 5.0
                        with self.lock:
                            self.cooldown_until = max(self.cooldown_until,
                                                      time.monotonic() + min(max(wait, 1), 60))
                raise RuntimeError(f'API {type(caught).__name__}; HTTP {getattr(caught, "status_code", "unknown")}') from None
            except Exception as caught:
                if row is not None:
                    row.setdefault('error', type(caught).__name__)
                # Never print an SDK exception body, request headers, or credentials.
                raise RuntimeError(f'Request failed: {type(caught).__name__}') from None
            finally:
                try:
                    if row is not None:
                        row['elapsed_seconds'] = round(time.monotonic() - tick, 3)
                        with self.log_lock, self.log_path.open('a', encoding='utf-8') as stream:
                            stream.write(json.dumps(row, ensure_ascii=False) + '\n')
                except Exception:
                    self.request_stop('API log write failed; inspect disk before resume')
                    raise
                finally:
                    if active:
                        with self.lock:
                            self.active_requests -= 1
                    self.slots.release()
        return complete

    def progress(self, planned):
        with self.lock:
            return {'planned': planned, 'processed_this_invocation': self.completed + self.failed,
                    'completed_this_invocation': self.completed, 'failed_this_invocation': self.failed,
                    'api_calls_total': self.total_calls, 'active_requests': self.active_requests,
                    'peak_requests': self.peak_requests, 'stop_reason': self.reason,
                    'elapsed_seconds': round(time.monotonic() - self.started, 1),
                    'worker_errors': len(self.user_errors)}
