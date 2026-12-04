"""Offline checks for run_logiqa_experiment.py, experiment_summary.py and compare_runs.py.

No network: a fake OpenAI client answers every role from verify_smoke.canned_reply.
  1. Equivalence: for 1 user x 2 sessions, the experiment runner sends exactly the same collaborator
     and simulator requests as the verified smoke runner, for baseline and full.
  2. Multi-user: notes restart per user; counts and denominators; comparison table.
  3. Transient session error -> retried and completed; persistent error -> failed after 3 attempts,
     notes unchanged, next session continues.
  4. Memory-update failure (baseline) -> session still judged, notes unchanged.
  5. Budget stop + resume reproduces the uninterrupted run.
  6. Refuses uncommitted code, existing run dir without --resume, and mismatched resume.
"""
import contextlib
import io
import json
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

TREE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TREE))
sys.path.insert(0, str(TREE / 'tests'))
os.environ.update(LITELLM_LOCAL_MODEL_COST_MAP='True', DO_NOT_TRACK='1', HF_HUB_OFFLINE='1')

import verify_smoke as vs  # noqa: E402

sys.addaudithook(vs.block_network)
import run_logiqa_experiment as exp  # noqa: E402
import run_logiqa_smoke as smoke  # noqa: E402
import experiment_summary as es  # noqa: E402
import compare_runs  # noqa: E402

ENV = {'DEEPSEEK_API_BASE': 'https://api.deepseek.com/v1', 'DEEPSEEK_API_KEY': 'offline-placeholder',
       'DEEPSEEK_MODEL': 'deepseek-flash'}
PROFILES = [{'i': n, 'persona': f'synthetic learner {n}', 'preferences': [vs.PREFERENCE, 'concise', 'polite']}
            for n in range(3)]


def problems(count):
    return [{'problem': vs.QUESTION if k == 0 else vs.NEXT_QUESTION, 'solution': 'B'} for k in range(count)]


class Fake:
    """Fake chat endpoint; `fail(kwargs, n)` may raise for the n-th request."""

    def __init__(self, fail=None):
        self.requests, self.steps, self.fail = [], [], fail

    def create(self, **kwargs):
        assert kwargs['model'] == 'deepseek-flash' and kwargs['extra_body']['thinking']['type'] == 'disabled'
        self.requests.append(kwargs)
        if self.fail:
            self.fail(kwargs, len(self.requests))
        content = vs.canned_reply(kwargs['messages'], self.steps)
        usage = SimpleNamespace(model_dump=lambda: {'prompt_tokens': 10, 'completion_tokens': 5, 'total_tokens': 15})
        choice = SimpleNamespace(message=SimpleNamespace(content=content), finish_reason='stop')
        return SimpleNamespace(choices=[choice], usage=usage, model='deepseek-flash')

    def client(self, **_):
        return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=self.create)))


@contextlib.contextmanager
def environment(out, sessions, fake, dirty=False):
    with contextlib.ExitStack() as stack:
        stack.enter_context(patch.object(exp, 'OUTPUT_ROOT', out))
        stack.enter_context(patch.object(exp, 'dotenv_values', return_value=ENV))
        stack.enter_context(patch.object(exp, 'OpenAI', side_effect=fake.client))
        stack.enter_context(patch.object(exp, 'git_state', return_value=('offline-test', dirty)))
        stack.enter_context(patch.object(exp.collaborator_module, 'token_counter', return_value=100))
        stack.enter_context(patch.object(exp.run, 'load_dataset', return_value=(problems(sessions), 'Solve the task.')))
        stack.enter_context(patch.object(exp.run, 'load_user_profiles', return_value=PROFILES))
        stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        yield


def run_experiment(out, group, users, sessions, fake=None, extra=(), dirty=False):
    fake = fake or Fake()
    with environment(out, sessions, fake, dirty):
        exp.main(['--group', group, '--run-name', 'test', '--users', str(users), '--sessions', str(sessions),
                  '--env-file', 'unused.env', *extra])
    return fake, out / 'experiments' / 'test' / group


def not_judge(requests):
    return [{k: r[k] for k in ('messages', 'temperature', 'max_tokens')} | {'json': 'response_format' in r}
            for r in requests if not r['messages'][0]['content'].startswith('You are an expert evaluator')]


def run_smoke(flags):
    fake = Fake()
    profile = PROFILES[0]
    with tempfile.TemporaryDirectory() as name, contextlib.ExitStack() as stack:
        stack.enter_context(patch.object(smoke, 'ROOT', Path(name)))
        stack.enter_context(patch.object(smoke, 'load_dotenv', return_value=False))
        stack.enter_context(patch.dict(os.environ, ENV))
        stack.enter_context(patch.object(smoke, 'OpenAI', side_effect=fake.client))
        stack.enter_context(patch.object(smoke.collaborator_module, 'token_counter', return_value=100))
        stack.enter_context(patch.object(smoke.run, 'load_dataset', return_value=(problems(2), 'Solve the task.')))
        stack.enter_context(patch.object(smoke.run, 'load_user_profiles', return_value=[profile]))
        stack.enter_context(patch.object(smoke.subprocess, 'check_output', return_value='offline-test'))
        stack.enter_context(patch.object(sys, 'argv', ['smoke'] + [a for f in flags for a in ('--mechanism', f)]))
        stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        smoke.main()
        folder, = (Path(name) / 'outputs').iterdir()
        result = json.loads((folder / 'results.json').read_text(encoding='utf-8'))
    return not_judge(fake.requests), result['sessions']


def load_sessions(folder):
    return [r for p in sorted((folder / 'users').glob('user_*.json'))
            for r in json.loads(p.read_text(encoding='utf-8'))['sessions']]


def check_equivalence(tmp):
    for group, flags in (('baseline', ()), ('full', ('boundary', 'contrast', 'twostage'))):
        smoke_requests, smoke_sessions = run_smoke(flags)
        fake, folder = run_experiment(tmp / group, group, 1, 2)
        assert not_judge(fake.requests) == smoke_requests, f'{group}: requests differ from smoke runner'
        ours = load_sessions(folder)
        for key in ('conversation', 'full_conversation_log', 'notes_before', 'agent_notes'):
            assert [s[key] for s in ours] == [s[key] for s in smoke_sessions], (group, key)
        print(f'equivalence with verified smoke runner: {group} OK ({len(smoke_requests)} requests)')


def check_multi_user(tmp):
    folders = {}
    for group in ('baseline', 'full'):
        _, folder = run_experiment(tmp, group, 2, 3)
        summary = json.loads((folder / 'summary.json').read_text(encoding='utf-8'))
        c, m = summary['counts'], summary['metrics']
        assert summary['run_status'] == 'complete'
        assert (c['planned'], c['completed'], c['failed'], c['pending'], c['judged']) == (6, 6, 0, 0, 6), c
        assert m['success_rate_judged'] == {'value': 1.0, 'numerator': 6.0, 'denominator': 6,
                                            'definition': 'correct / judged sessions (official)'}
        assert m['corrections_mean']['denominator'] == 6 and m['corrections_mean']['numerator'] == 2
        sessions = load_sessions(folder)
        assert [s['notes_before'] == '' for s in sessions] == [True, False, False, True, False, False]
        rows = [json.loads(line) for line in open(folder / 'api_calls.jsonl', encoding='utf-8')]
        assert {r['phase'] for r in rows} == {'conversation', 'memory_update', 'judge'}
        assert summary['cost']['tokens']['total_tokens'] == 15 * len(rows)
        folders[group] = folder
    base, full, paired, problems_ = compare_runs.compare(folders['baseline'], folders['full'])
    assert problems_ == [] and paired == {'both_correct': 6, 'baseline_only': 0, 'full_only': 0,
                                          'both_wrong': 0, 'pairs': 6}, (problems_, paired)
    text = compare_runs.table(base, full, paired, problems_)
    assert '100.0% (6/6)' in text and '0.333 (2/6)' in text
    print('multi-user restart, denominators and comparison table OK')


def check_failures(tmp):
    # Transient: the first answer request of session 2 (user 0) raises once.
    seen = {'starts': 0, 'raised': False}

    def transient(kwargs, n):
        first = kwargs['messages'][0]['content']
        if first.startswith('You are a user simulator') and len(kwargs['messages']) == 2:
            seen['starts'] += 1
        if seen['starts'] == 2 and not seen['raised'] and first.startswith('You are an AI agent helping') is False \
                and first.startswith(('You are a collaborative AI agent helping', 'You are an AI agent helping')):
            seen['raised'] = True
            raise ConnectionError('simulated timeout')
    _, folder = run_experiment(tmp / 't', 'baseline', 1, 3, Fake(transient))
    user = json.loads((folder / 'users' / 'user_00.json').read_text(encoding='utf-8'))
    assert seen['raised']
    assert [len(r['attempts']) for r in user['session_records']] == [1, 2, 1], user['session_records']
    assert user['session_records'][1]['attempts'][0]['error'].startswith('API request failed: ConnectionError')
    c = json.loads((folder / 'summary.json').read_text(encoding='utf-8'))['counts']
    assert (c['completed'], c['sessions_needing_retry'], c['completed_after_retry'], c['failed_session_attempts']) == (3, 1, 1, 1)

    # Persistent: every task-view request of session 2 fails -> 3 attempts, session failed.
    state = {'starts': 0}

    def persistent(kwargs, n):
        first = kwargs['messages'][0]['content']
        if first.startswith('You are a user simulator') and len(kwargs['messages']) == 2:
            state['starts'] += 1
        if 2 <= state['starts'] <= 4 and first.startswith('Prepare a task-only view'):
            raise ConnectionError('simulated outage')
    _, folder = run_experiment(tmp / 'p', 'full', 1, 3, Fake(persistent))
    user = json.loads((folder / 'users' / 'user_00.json').read_text(encoding='utf-8'))
    records = user['session_records']
    assert [r['status'] for r in records] == ['completed', 'failed', 'completed']
    assert len(records[1]['attempts']) == 3 and all(a['status'] == 'error' for a in records[1]['attempts'])
    first, third = user['sessions']
    assert third['notes_before'] == first['agent_notes']['agent_notes'], 'notes must skip the failed session'
    summary = json.loads((folder / 'summary.json').read_text(encoding='utf-8'))
    assert summary['metrics']['success_rate_planned']['denominator'] == 3
    assert summary['metrics']['success_rate_judged']['denominator'] == 2
    print('session retry (transient) and failure after 3 attempts (persistent) OK')

    # Memory update failure in the baseline: the notes call raises once (no rerun of memory update).
    flag = {'done': False}

    def memory(kwargs, n):
        if kwargs['messages'][0]['content'].startswith('You are a collaborative AI agent learning') and not flag['done']:
            flag['done'] = True
            raise ConnectionError('simulated outage')
    _, folder = run_experiment(tmp / 'm', 'baseline', 1, 2, Fake(memory))
    user = json.loads((folder / 'users' / 'user_00.json').read_text(encoding='utf-8'))
    assert [r['memory_update'] for r in user['session_records']] == ['failed', 'ok']
    assert user['sessions'][0]['evaluation']['accuracy']['accuracy'] == 1
    assert user['sessions'][1]['notes_before'] == ''
    summary = json.loads((folder / 'summary.json').read_text(encoding='utf-8'))
    assert summary['metrics']['memory_update_failure_rate']['numerator'] == 1
    print('memory-update failure recorded, session still scored, notes unchanged OK')


def check_resume(tmp):
    _, whole = run_experiment(tmp / 'whole', 'full', 2, 3)
    _, part = run_experiment(tmp / 'part', 'full', 2, 3, extra=('--max-api-calls', '45'))  # stops inside a session
    stopped = json.loads((part / 'summary.json').read_text(encoding='utf-8'))
    assert stopped['run_status'] == 'stopped_budget' and stopped['counts']['pending'] > 0, stopped['counts']
    assert stopped['cost']['api_calls_total'] <= 45
    _, part = run_experiment(tmp / 'part', 'full', 2, 3, extra=('--resume', '--max-api-calls', '100000'))
    final = json.loads((part / 'summary.json').read_text(encoding='utf-8'))
    assert final['run_status'] == 'complete' and final['counts']['pending'] == 0
    for key in ('conversation', 'notes_before', 'agent_notes', 'evaluation'):
        assert [s[key] for s in load_sessions(part)] == [s[key] for s in load_sessions(whole)], key
    assert final['cost']['invocations'] == 2 and final['cost']['api_calls_rerun_or_unsaved'] > 0
    print('budget stop and resume reproduce the uninterrupted run OK')


def check_refusals(tmp):
    for extra, dirty, where in (((), True, 'r1'), ((), False, 'r2'), (('--resume',), False, 'r3')):
        if where == 'r2':
            run_experiment(tmp / where, 'baseline', 1, 1)
        try:
            run_experiment(tmp / where, 'baseline', 1, 1, extra=extra, dirty=dirty)
        except SystemExit:
            continue
        raise AssertionError(f'expected refusal: {where}')
    run_experiment(tmp / 'r4', 'baseline', 1, 1)
    try:
        run_experiment(tmp / 'r4', 'baseline', 1, 2, extra=('--resume',))
    except SystemExit as stop:
        assert 'session_count' in str(stop)
    else:
        raise AssertionError('resume with different settings must be refused')
    print('refusals (uncommitted code, existing dir, nothing to resume, mismatched resume) OK')


def main():
    with tempfile.TemporaryDirectory() as name:
        tmp = Path(name)
        check_equivalence(tmp / 'eq')
        check_multi_user(tmp / 'mu')
        check_failures(tmp / 'f')
        check_resume(tmp / 'res')
        check_refusals(tmp / 'ref')
    print('verify_experiment: all checks passed')


if __name__ == '__main__':
    main()
