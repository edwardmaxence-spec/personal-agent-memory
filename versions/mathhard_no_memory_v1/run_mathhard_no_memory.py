"""No Memory MATH-Hard: fixed reference inputs, 5 users x 20 sessions.
No cross-session notes, no reflection, no scaffolding, no mechanisms.
Shares the existing turn loop, transport, scoring and failure rules.
Codex writes only; DS runs checks and experiments.
"""
import argparse
from copy import copy
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import sys
import threading
import time
from unittest.mock import patch
from urllib.parse import urlparse

os.environ.setdefault('LITELLM_LOCAL_MODEL_COST_MAP', 'True')

from dotenv import dotenv_values
import collaborativeagents
import run
import run_logiqa_experiment as legacy
from collaborativeagents.agents import CollaboratorAgent
from collaborativeagents.conversation_generator import ConversationGenerator
from collaborativeagents.conversation_evaluator import ConversationEvaluator
from collaborativeagents.twostage import SOLVE_MAX_TOKENS
from parallel_runtime import ParallelRuntime, read_json, write_json
import parallel_summary

ROOT = Path(__file__).resolve().parent
DATASET = 'math-hard'
SOURCE_COMMIT = '2ddd29dc71cad77a80de795b59361d82fdf16db8'
FROZEN = ('group', 'mechanisms', 'evidence_source', 'dataset', 'user_indices', 'session_count',
          'samples_sha256', 'profiles_sha256', 'model_all_roles', 'api_base', 'thinking',
          'code_sha256', 'max_turns', 'session_attempts', 'judge_attempts',
          'collaborator_retries', 'internal_solve_max_tokens')


def timestamp():
    return datetime.now().astimezone().isoformat(timespec='seconds')


def code_hash():
    digest = hashlib.sha256()
    paths = sorted(p for p in ROOT.rglob('*.py') if not any(
        part in {'outputs', '.venv', '__pycache__', '.git'} for part in p.relative_to(ROOT).parts))
    for path in paths:
        digest.update(path.relative_to(ROOT).as_posix().encode())
        digest.update(b'\0')
        digest.update(path.read_bytes())
    return digest.hexdigest()


def check_source_snapshot():
    manifest = read_json(ROOT / 'SOURCE_MANIFEST.json')
    overrides = manifest.get('approved_overrides', {})
    for entry in manifest['copied_python']:
        path = ROOT / entry['path']
        expected = overrides.get(entry['path'], {}).get('sha256', entry['sha256'])
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise RuntimeError(f'Preserved v4 source changed: {entry["path"]}; do not run silently.')


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--group', choices=('no_memory',), default='no_memory')
    parser.add_argument('--users', type=int, default=5)
    parser.add_argument('--sessions', type=int, default=20)
    parser.add_argument('--user-workers', type=int, default=5)
    parser.add_argument('--api-concurrency', type=int, default=10)
    parser.add_argument('--env-file', type=Path, required=True)
    parser.add_argument('--run-name', required=True)
    parser.add_argument('--reference-root', type=Path, required=True,
                        help='Completed baseline/full 5x20 run; read-only input source')
    parser.add_argument('--output-root', type=Path, default=ROOT / 'outputs' / 'experiments')
    parser.add_argument('--max-api-calls', type=int, help='Per-group total including earlier invocations')
    parser.add_argument('--max-hours', type=float, default=24)
    parser.add_argument('--request-timeout', type=float, default=120)
    parser.add_argument('--progress-seconds', type=float, default=15)
    parser.add_argument('--prepare-only', action='store_true', help='Load/cache inputs, no model API calls')
    parser.add_argument('--resume', action='store_true')
    args = parser.parse_args(argv)
    if args.users != 5 or args.sessions != 20:
        parser.error('This entry is restricted to the reference 5 users x 20 sessions.')
    if not 1 <= args.sessions <= 20 or not 1 <= args.users <= 100:
        parser.error('Use 1..100 users, 1..20 sessions.')
    if min(args.user_workers, args.api_concurrency) < 1:
        parser.error('Concurrency must be positive.')
    if args.max_hours <= 0 or args.request_timeout <= 0 or args.progress_seconds <= 0:
        parser.error('Time limits must be positive.')
    if args.max_api_calls is not None and args.max_api_calls < 1:
        parser.error('Request budget must be positive.')
    if Path(args.run_name).name != args.run_name or args.run_name in ('.', '..'):
        parser.error('run-name must be a single directory name.')
    return args


def run_user(folder, user_index, profile, samples, description, mechanisms, runtime):
    """One exclusive worker owns this user's notes/checkpoint. Never parallelize its sessions."""
    path = folder / 'users' / f'user_{user_index:02d}.json'
    record = read_json(path) if path.exists() else {
        'user_index': user_index, 'profile': profile, 'notes': '', 'next_session': 0,
        'sessions': [], 'session_records': []}
    if record['profile'] != profile or record['next_session'] > len(samples):
        raise RuntimeError(f'Checkpoint does not match user {user_index}')
    if record.get('notes') or any(s.get('notes_before') or s.get('notes_after') for s in record['sessions']):
        raise RuntimeError('No Memory checkpoint contains notes; do not continue.')
    model_name = 'deepseek/' + runtime.settings['DEEPSEEK_MODEL']
    runtime.local.calls = 0
    runtime.local.context = {}
    generator = ConversationGenerator(user_task_description=description, user_persona=profile['persona'],
        user_preferences='\n'.join(f'{i+1}. {p}' for i, p in enumerate(profile['preferences'])),
        max_turns=legacy.MAX_TURNS, with_proper_scaffolding=False,
        num_retries=legacy.SESSION_ATTEMPTS, batch_size=1,
        user_model_name=model_name, collaborator_model_name=model_name,
        mechanisms=mechanisms, evidence_source=legacy.EVIDENCE_SOURCE)
    evaluator = ConversationEvaluator(DATASET, num_retries=1, model_name=model_name)
    try:
        for index in range(record['next_session'], len(samples)):
            if runtime.stop_reason():
                return 'stopped'
            runtime.emit(f'USER {user_index:03d} SESSION {index+1:02d}/{len(samples)} START')
            # Same turn loop and judge, but NO reflection update or notes transfer.
            status = run_no_memory_session(index, samples[index], record, generator, mechanisms,
                model_name, evaluator, runtime.state, user_index)
            if status == 'stopped':
                return 'stopped'
            record['next_session'] = index + 1
            write_json(path, record)
            with runtime.lock:
                runtime.completed += status == 'completed'
                runtime.failed += status == 'failed'
            runtime.emit(f'USER {user_index:03d} SESSION {index+1:02d}/{len(samples)} SAVED {status}')
        return 'done'
    finally:
        runtime.close_client()


def prior_api_calls(path):
    maximum = 0
    if path.exists():
        with path.open(encoding='utf-8') as stream:
            for number, line in enumerate(stream, 1):
                try:
                    row = json.loads(line)
                except ValueError:
                    raise RuntimeError(f'Invalid API log row {number}; preserve and inspect before resume.') from None
                maximum = max(maximum, row['call'])
    return maximum


def run_group(args, group, settings, samples, profiles, description, snapshot_hash):
    folder = args.output_root / args.run_name / group
    mechanisms = frozenset()
    config = {'group': group, 'mechanisms': sorted(mechanisms),
        'method': 'official No Memory semantics; shared recorded turn loop',
        'agent_notes': None, 'with_proper_scaffolding': False,
        'reflection_updates': False, 'cross_session_memory': False,
        'reference_root': str(args.reference_root.resolve()),
        'reference_code_sha256': read_json(args.reference_root / 'baseline' / 'config.json')['code_sha256'],
        'evidence_source': legacy.EVIDENCE_SOURCE if mechanisms else None,
        'dataset': DATASET, 'source_cache': 'reference baseline/inputs.json (original math_hard/testset_size20_seed42.json)',
        'sample_order': 'exact saved reference order; no resampling', 'session_count': args.sessions,
        'samples_sha256': legacy.sha(samples), 'profiles_sha256': legacy.sha(profiles),
        'user_indices': list(range(args.users)), 'user_ids': [p['i'] for p in profiles],
        'model_all_roles': settings['DEEPSEEK_MODEL'], 'api_base': settings['DEEPSEEK_API_BASE'],
        'thinking': 'disabled', 'source_commit': SOURCE_COMMIT,
        'git_head': 'snapshot:' + snapshot_hash, 'code_sha256': snapshot_hash,
        'version_note': 'no-memory-v1: independent additive entry; no core algorithm files changed; git_head is a content hash.',
        'max_turns': legacy.MAX_TURNS, 'session_attempts': legacy.SESSION_ATTEMPTS,
        'judge_attempts': legacy.JUDGE_ATTEMPTS, 'collaborator_retries': legacy.COLLABORATOR_RETRIES,
        'api_transport_retries': 0, 'outer_retry_layers': 'none above session',
        'internal_solve_max_tokens': SOLVE_MAX_TOKENS if mechanisms else None,
        'default_collaborator_max_tokens': 2048,
        'max_user_workers': min(args.user_workers, args.users), 'api_concurrency': args.api_concurrency,
        'structured_output': 'Same v4 JSON adapter for simulated user/judge; collaborator free text',
        'note_metrics': 'Same v4 denominators; memory update is not applicable; reminders/messages cover completed sessions'}
    exists = (folder / 'config.json').exists()
    if folder.exists() and not exists:
        raise RuntimeError(f'Partial output directory: {folder}; inspect before proceeding.')
    if exists and not args.resume:
        raise RuntimeError(f'{folder} exists; inspect it, then use --resume explicitly if appropriate.')
    if args.resume and not exists:
        raise RuntimeError(f'Nothing to resume in {folder}')
    folder.mkdir(parents=True, exist_ok=True)
    lock_path = folder / '.run.lock'
    try:
        lock_fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        raise RuntimeError(f'Run lock exists: {lock_path}. Check PID/process; do not launch a duplicate.') from None
    invocation = None
    runtime = None
    status = 'initializing'
    workers = None
    try:
        with os.fdopen(lock_fd, 'w', encoding='utf-8') as stream:
            json.dump({'pid': os.getpid(), 'started': timestamp(), 'group': group}, stream)
        if exists:
            saved = read_json(folder / 'config.json')
            changed = [key for key in FROZEN if saved.get(key) != config.get(key)]
            if changed:
                raise RuntimeError(f'Resume mismatch: {changed}')
            # Concurrency may change on explicit resume, recorded for each invocation.
            config = saved
        else:
            config['invocations'] = []
            write_json(folder / 'config.json', config)
        (folder / 'users').mkdir(exist_ok=True)
        write_json(folder / 'inputs.json', {'samples': samples, 'profiles': profiles,
                                           'user_task_description': description})
        if args.prepare_only:
            print(f'PREPARED {group}: users={len(profiles)}, sessions={len(samples)}, no model calls. {folder}', flush=True)
            status = 'prepared'
            return status
        log_path = folder / 'api_calls.jsonl'
        prior = prior_api_calls(log_path)
        runtime = ParallelRuntime(settings=settings, log_path=log_path, prior_calls=prior,
            max_calls=args.max_api_calls or 160 * args.users * args.sessions,
            max_hours=args.max_hours, api_concurrency=args.api_concurrency,
            request_timeout=args.request_timeout, simulator_contract=legacy.SIMULATOR_CONTRACT)
        invocation = {'started': timestamp(), 'code_sha256': snapshot_hash,
            'prior_api_calls': prior, 'max_api_calls_total': runtime.max_calls,
            'max_hours': args.max_hours, 'max_user_workers': min(args.user_workers, args.users),
            'api_concurrency': args.api_concurrency, 'request_timeout': args.request_timeout}
        config['invocations'].append(invocation)
        write_json(folder / 'config.json', config)
        print(f'OUTPUT_DIR={folder}', flush=True)
        status = 'running'
        # Patch role transports ONCE, before threads start, and restore AFTER they all stop.
        with patch.object(legacy.collaborator_module, 'llm_completion', runtime.adapter('collaborator_and_memory')), \
             patch.object(legacy.user_module, 'llm_completion', runtime.adapter('simulated_user')), \
             patch.object(legacy.evaluator_module, 'completion', runtime.adapter('judge')):
            workers = ThreadPoolExecutor(max_workers=min(args.user_workers, args.users))
            pending = {workers.submit(run_user, folder, index, profile, samples, description,
                         mechanisms, runtime): index for index, profile in enumerate(profiles)}
            try:
                while pending:
                    done, _ = wait(pending, timeout=args.progress_seconds, return_when=FIRST_COMPLETED)
                    for future in done:
                        index = pending.pop(future)
                        try:
                            future.result()
                        except Exception as caught:
                            # Do not let one worker corrupt another user's checkpoint.
                            runtime.user_errors.append({'user': index, 'error_type': type(caught).__name__})
                            runtime.emit(f'USER {index} WORKER ERROR {type(caught).__name__}; inspect logs/checkpoint')
                    progress = runtime.progress(args.users * args.sessions)
                    write_json(folder / 'progress.json', progress)
                    runtime.emit('PROGRESS ' + json.dumps(progress, ensure_ascii=False))
            except BaseException:
                runtime.request_stop('coordinator interrupted')
                raise
            finally:
                # In-flight SDK calls use finite timeouts; do not restore transport under workers.
                workers.shutdown(wait=True, cancel_futures=True)
                workers = None
        status = ('stopped_budget' if runtime.stop_reason() else
                  'incomplete_worker_errors' if runtime.user_errors else 'complete')
    except KeyboardInterrupt:
        status = 'interrupted'
        raise
    except Exception:
        status = 'error'
        raise
    finally:
        try:
            if workers is not None:
                if runtime is not None:
                    runtime.request_stop('coordinator error')
                workers.shutdown(wait=True, cancel_futures=True)
            if invocation is not None:
                invocation.update(ended=timestamp(), status=status,
                    elapsed_seconds=round(time.monotonic() - runtime.started, 2),
                    api_calls=runtime.total_calls - invocation['prior_api_calls'],
                    peak_api_requests=runtime.peak_requests, stop_reason=runtime.stop_reason(),
                    worker_errors=runtime.user_errors)
                write_json(folder / 'config.json', config)
                summary = parallel_summary.summarize(folder)
                if summary['counts']['pending'] and status == 'complete':
                    status = 'incomplete'
                    invocation['status'] = status
                    write_json(folder / 'config.json', config)
                summary['run_status'] = status
                summary['memory_applicable'] = False
                write_json(folder / 'summary.json', summary)
                print(json.dumps(legacy.experiment_summary.headline(summary), ensure_ascii=False), flush=True)
        finally:
            try:
                lock_path.unlink()
            except PermissionError:
                print(f'NOTICE: run ended, but volume forbids deleting lock {lock_path}; inspect before next launch.', flush=True)
    return status



def load_reference(args, settings):
    configs = [read_json(args.reference_root / group / 'config.json') for group in ('baseline', 'full')]
    inputs = [read_json(args.reference_root / group / 'inputs.json') for group in ('baseline', 'full')]
    if inputs[0] != inputs[1]:
        raise RuntimeError('Reference groups do not have identical saved inputs.')
    expected = {'dataset': DATASET, 'session_count': 20, 'user_indices': list(range(5)),
        'model_all_roles': settings['DEEPSEEK_MODEL'], 'api_base': settings['DEEPSEEK_API_BASE'],
        'thinking': 'disabled', 'max_turns': legacy.MAX_TURNS,
        'session_attempts': legacy.SESSION_ATTEMPTS, 'judge_attempts': legacy.JUDGE_ATTEMPTS,
        'collaborator_retries': legacy.COLLABORATOR_RETRIES, 'api_transport_retries': 0,
        'default_collaborator_max_tokens': 2048,
        'max_user_workers': min(args.user_workers, args.users), 'api_concurrency': args.api_concurrency}
    for group, config in zip(('baseline', 'full'), configs):
        bad = [key for key, value in expected.items() if config.get(key) != value]
        if bad:
            raise RuntimeError(f'Reference {group} config mismatch: {bad}')
        summary = read_json(args.reference_root / group / 'summary.json')
        counts = summary['counts']
        if counts['planned'] != 100 or counts['pending'] != 0 or counts['judged'] != counts['completed']:
            raise RuntimeError('Reference is not a finished, fully judged 5x20 run.')
    if configs[0].get('mechanisms') or set(configs[1].get('mechanisms', [])) != {'contrast', 'boundary', 'twostage'}:
        raise RuntimeError('Wrong reference methods.')
    if configs[1].get('internal_solve_max_tokens') != 2048:
        raise RuntimeError('Reference full solver budget is not 2048.')
    payload = inputs[0]
    samples, profiles = payload['samples'], payload['profiles']
    if len(samples) != 20 or len(profiles) != 5:
        raise RuntimeError('Reference must contain exactly 5 profiles and 20 samples.')
    for config in configs:
        if config['samples_sha256'] != legacy.sha(samples) or config['profiles_sha256'] != legacy.sha(profiles):
            raise RuntimeError('Saved input hash mismatch.')
    return samples, profiles, payload['user_task_description']


def run_no_memory_session(index, sample, record, generator, mechanisms, model_name, evaluator, state, user_index):
    if mechanisms or record['notes']:
        raise RuntimeError('No Memory must not have mechanisms or notes.')
    tick, calls_before = time.monotonic(), state['calls']
    entry = {'session_index': index, 'notes_before_chars': 0}
    state['context'] = {'user': user_index, 'session': index, 'phase': 'conversation'}
    # Fresh assistant, same defaults as official generate_conversation except num_retries
    # explicitly matches the recent comparison (1); session attempts remain 3.
    agent = CollaboratorAgent(model_name=model_name, agent_notes=None,
        with_proper_scaffolding=False, mechanisms=(), num_retries=legacy.COLLABORATOR_RETRIES)
    # This shared loop performs no reflection. It is the same user/assistant turn loop
    # as official generate_conversation, with attempt logging added in the saved v4 source.
    result = generator.generate_conversation_with_reflective_agent(sample, agent)
    if state['stop']:
        return 'stopped'
    entry['attempts'] = generator.attempt_log
    if result is None:
        entry.update(status='failed', memory_update='not_applicable', judge='not_run')
    else:
        entry.update(status='completed', memory_update='not_applicable')
        result.update(notes_before='', notes_after='', session_index=index,
                      memory_mode='no_memory', agent_notes=None)
        state['context'] = {'user': user_index, 'session': index, 'phase': 'judge'}
        judge_errors = []
        for _ in range(legacy.JUDGE_ATTEMPTS):
            try:
                evaluator.evaluate_conversation(result)
                break
            except Exception as caught:
                if state['stop']:
                    return 'stopped'
                judge_errors.append(f'{type(caught).__name__}: {str(caught)[:200]}')
        entry['judge'] = 'ok' if 'evaluation' in result else 'failed'
        entry['judge_errors'] = judge_errors
        record['sessions'].append(result)
    # Deliberately never call update_session_notes; the saved notes remain empty.
    entry['elapsed_seconds'] = round(time.monotonic() - tick, 2)
    entry['api_calls'] = state['calls'] - calls_before
    record['session_records'].append(entry)
    state['context'] = {}
    print(f'  -> {entry["status"]}; attempts={len(entry["attempts"])}; memory=not_applicable; '
          f'judge={entry["judge"]}; calls={entry["api_calls"]}', flush=True)
    return entry['status']


def main(argv=None):
    args = parse_args(argv)
    if Path(collaborativeagents.__file__).resolve().parent.parent != ROOT:
        raise RuntimeError('Wrong collaborativeagents import; use this snapshot as working directory.')
    check_source_snapshot()
    if SOLVE_MAX_TOKENS != 2048:
        raise RuntimeError('This version requires SOLVE_MAX_TOKENS=2048; no request sent.')
    settings = dotenv_values(args.env_file)
    base = (settings.get('DEEPSEEK_API_BASE') or '').rstrip('/')
    model = settings.get('DEEPSEEK_MODEL') or ''
    if urlparse(base).hostname != 'api.deepseek.com' or urlparse(base).scheme != 'https':
        raise RuntimeError('Expected official DeepSeek HTTPS endpoint; no request sent.')
    if model != 'deepseek-flash' or not settings.get('DEEPSEEK_API_KEY'):
        raise RuntimeError('Expected deepseek-flash and configured key; no request sent.')
    settings['DEEPSEEK_API_BASE'] = base
    # Read the completed reference input verbatim; never resample or expose preferences to the assistant.
    samples, profiles, description = load_reference(args, settings)
    if len(samples) != args.sessions or len(profiles) != args.users:
        raise RuntimeError('Not enough cached samples or user profiles; do not silently shrink the run.')
    snapshot_hash = code_hash()
    groups = ('no_memory',)
    for position, group in enumerate(groups):
        group_args = copy(args)
        if (args.resume and args.group == 'both' and position > 0 and
                not (args.output_root / args.run_name / group).exists()):
            # Resume the first group, then start a not-yet-created second group once.
            group_args.resume = False
        status = run_group(group_args, group, settings, samples, profiles, description, snapshot_hash)
        if status not in ('complete', 'prepared'):
            print(f'STOPPED at {group}: {status}; not automatically starting another group.', flush=True)
            return 2
    if not args.prepare_only:
        from compare_mathhard_three_groups import compare_three
        compare_three(args.reference_root, args.output_root / args.run_name / 'no_memory',
                      args.output_root / args.run_name)
    return 0


if __name__ == '__main__':
    sys.exit(main())
