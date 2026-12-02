"""LogiQA multi-session experiment: original Reflection Memory vs the full version (①②③).

Two groups only (decision 2026-12-02):
  baseline  all mechanisms off = original Reflection Memory with proper scaffolding
  full      contrast + boundary + twostage, public evidence

Both groups share everything else: first N user profiles in file order, the first S questions of
the seed-42 LogiQA cache in file order, deepseek-flash for collaborator, simulated user and judge,
thinking disabled, the original prompts, sampling settings and the same failure rules below.

Retry and failure rules (identical for both groups)
  API transport      no retries (OpenAI SDK max_retries=0; litellm num_retries is not used).
  Session            up to SESSION_ATTEMPTS=3 whole-session attempts, first try included, only when
                     an exception interrupts the conversation (API error, simulator output protocol
                     failure, collaborator/mechanism failure). A wrong answer never triggers a rerun.
                     After 3 failed attempts the session is recorded as failed, notes stay unchanged
                     and the run continues with the next question.
  Memory update      no rerun. If it fails, the finished conversation is still scored and the notes
                     stay unchanged; the failure is recorded.
  Judge              up to JUDGE_ATTEMPTS=3 per session; still failing -> recorded as unjudged.
  No outer retry     nothing in this runner repeats a user or a whole run. (Official run.py would add
                     a further outer loop around session + notes; it is not used here.)
  Mechanism-internal step retries (full group only) are part of the method and are logged separately.

Budget: the run stops (status "stopped_budget") before exceeding --max-api-calls or --max-hours. A
stopped or interrupted run continues exactly where it left off with --resume.
"""
import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse
from unittest.mock import patch

os.environ.setdefault('LITELLM_LOCAL_MODEL_COST_MAP', 'True')
from dotenv import dotenv_values
from openai import OpenAI, APIError

ROOT = Path(__file__).resolve().parent
OUTPUT_ROOT = ROOT / 'outputs'
import run
import collaborativeagents
import collaborativeagents.agents.collaborator_agent as collaborator_module
import collaborativeagents.agents.user_agent as user_module
import collaborativeagents.conversation_evaluator as evaluator_module
from collaborativeagents.agents import CollaboratorAgent
from collaborativeagents.conversation_generator import ConversationGenerator
from collaborativeagents.conversation_evaluator import ConversationEvaluator
import experiment_summary
from collaborativeagents.twostage import SOLVE_MAX_TOKENS

GROUPS = {'baseline': (), 'full': ('boundary', 'contrast', 'twostage')}
SESSION_ATTEMPTS = 3
JUDGE_ATTEMPTS = 3
MAX_TURNS = 10
COLLABORATOR_RETRIES = 1  # same as the verified smoke runs; mechanism steps have their own retries
EVIDENCE_SOURCE = 'public'
SIMULATOR_CONTRACT = ('\n\n[Simulator output contract: continue your assigned USER SIMULATOR role. '
    'Return the complete JSON object specified by your system instructions, with '
    'preference_1_satisfied, preference_2_satisfied, preference_3_satisfied, enforce_preferences, '
    'reasoning, draft_answer, should_terminate, and response. '
    'The natural-language reply to the agent belongs ONLY in the response string. '
    'Do not output a plain conversation reply outside JSON.]')
COMPARABLE = ('group', 'mechanisms', 'evidence_source', 'dataset', 'user_indices', 'session_count',
              'samples_sha256', 'profiles_sha256', 'model_all_roles', 'api_base', 'thinking', 'git_head',
              'max_turns', 'session_attempts', 'judge_attempts', 'collaborator_retries')


class BudgetReached(RuntimeError):
    pass


def write_json(path, obj):
    """Direct write: this volume forbids the temp-file rename used by the smoke runner (WinError 5)."""
    with open(path, 'w', encoding='utf-8') as stream:
        stream.write(json.dumps(obj, ensure_ascii=False, indent=2))


def read_json(path):
    with open(path, encoding='utf-8') as stream:
        return json.load(stream)


def git_state(root):
    head = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=root, text=True).strip()
    dirty = subprocess.check_output(['git', 'status', '--porcelain', '--untracked-files=no'],
                                    cwd=root, text=True).strip()
    return head, bool(dirty)


def sha(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()


def count_lines(path):
    if not path.exists():
        return 0
    with open(path, encoding='utf-8') as stream:
        return sum(1 for line in stream if line.strip())


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--group', required=True, choices=sorted(GROUPS))
    parser.add_argument('--run-name', required=True, help='outputs/experiments/<run-name>/<group>')
    parser.add_argument('--users', type=int, default=1, help='first N user profiles in file order')
    parser.add_argument('--sessions', type=int, default=20, help='first S questions of the cache, in order')
    parser.add_argument('--env-file', required=True, help='local .env with DEEPSEEK_API_BASE/KEY/MODEL')
    parser.add_argument('--max-api-calls', type=int, help='total over all invocations; default 160 per session')
    parser.add_argument('--max-hours', type=float, default=12.0, help='wall-clock limit for this invocation')
    parser.add_argument('--request-timeout', type=float, default=120.0)
    parser.add_argument('--resume', action='store_true', help='continue an existing run directory')
    parser.add_argument('--allow-dirty', action='store_true', help='testing only: allow uncommitted code')
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    if not 1 <= args.sessions <= 20 or args.users < 1:
        sys.exit('Use 1..20 sessions and at least one user.')
    mechanisms = frozenset(GROUPS[args.group])
    if Path(collaborativeagents.__file__).resolve().parent.parent != ROOT:
        sys.exit(f'collaborativeagents imported from {collaborativeagents.__file__}, not this worktree.')
    head, dirty = git_state(ROOT)
    if dirty and not args.allow_dirty:
        sys.exit('Tracked files have uncommitted changes. Commit first so results map to one code version.')
    settings = dotenv_values(args.env_file)
    base = (settings.get('DEEPSEEK_API_BASE') or '').rstrip('/')
    model = settings.get('DEEPSEEK_MODEL') or ''
    key = settings.get('DEEPSEEK_API_KEY') or ''
    if urlparse(base).hostname != 'api.deepseek.com' or urlparse(base).scheme != 'https':
        sys.exit('Expected the official HTTPS DeepSeek endpoint in the env file. No request sent.')
    if not key or model != 'deepseek-flash':
        sys.exit('Expected a configured key and DEEPSEEK_MODEL=deepseek-flash. No request sent.')

    data, description = run.load_dataset('logiqa', 20)
    samples = data[:args.sessions]
    all_profiles = run.load_user_profiles()
    profiles = all_profiles[:args.users]
    folder = OUTPUT_ROOT / 'experiments' / args.run_name / args.group
    config = {
        'group': args.group, 'mechanisms': sorted(mechanisms),
        'method': 'full version (contrast+boundary+twostage)' if mechanisms else
                  'original Reflection Memory with proper scaffolding',
        'evidence_source': EVIDENCE_SOURCE if mechanisms else None,
        'dataset': 'logiqa', 'source_cache': 'testset_size20_seed42', 'session_count': args.sessions,
        'sample_order': 'cache file order', 'samples_sha256': sha(samples),
        'user_indices': list(range(args.users)), 'user_ids': [p['i'] for p in profiles],
        'profiles_sha256': sha(profiles), 'max_turns': MAX_TURNS,
        'model_all_roles': model, 'api_base': base, 'thinking': 'disabled',
        'git_head': head, 'session_attempts': SESSION_ATTEMPTS, 'judge_attempts': JUDGE_ATTEMPTS,
        'collaborator_retries': COLLABORATOR_RETRIES, 'api_transport_retries': 0,
        'outer_retry_layers': 'none above the session; memory update is not rerun',
        'structured_output': 'JSON object enforced for simulated user and judge; simulator final input '
                             'repeats output contract; collaborator remains free text',
        'note_metrics': 'see experiment_summary.py for every denominator',
        # Method-internal budget difference, recorded explicitly for interpretation.
        'internal_solve_max_tokens': SOLVE_MAX_TOKENS if 'twostage' in mechanisms else None,
        'default_collaborator_max_tokens': 2048,
    }
    if (folder / 'config.json').exists():
        if not args.resume:
            sys.exit(f'{folder} already exists. Use --resume to continue it, or choose another --run-name.')
        saved = read_json(folder / 'config.json')
        changed = [k for k in COMPARABLE if saved.get(k) != config.get(k)]
        if changed:
            sys.exit(f'Cannot resume: settings differ from the saved run: {changed}')
        config = saved
    elif args.resume:
        sys.exit(f'Nothing to resume at {folder}.')
    else:
        (folder / 'users').mkdir(parents=True)
        config['invocations'] = []
        write_json(folder / 'config.json', config)

    limit = args.max_api_calls or 160 * args.users * args.sessions
    log_path = folder / 'api_calls.jsonl'
    prior_calls = count_lines(log_path)
    started = time.monotonic()
    invocation = {'started': datetime.now().isoformat(timespec='seconds'), 'git_head': head,
                  'max_api_calls_total': limit, 'max_hours': args.max_hours, 'prior_api_calls': prior_calls}
    config['invocations'].append(invocation)
    write_json(folder / 'config.json', config)
    print(f'OUTPUT_DIR={folder}', flush=True)

    client = OpenAI(api_key=key, base_url=base, timeout=args.request_timeout, max_retries=0)
    state = {'calls': prior_calls, 'context': {}, 'stop': None}

    def adapter(role):
        def complete(*, model=None, messages=None, num_retries=None, **kwargs):
            if state['calls'] >= limit:
                state['stop'] = f'max_api_calls={limit} reached'
            elif time.monotonic() - started > args.max_hours * 3600:
                state['stop'] = f'max_hours={args.max_hours} reached'
            if state['stop']:
                raise BudgetReached(state['stop'])
            state['calls'] += 1
            if role == 'simulated_user':
                messages = [dict(message) for message in messages]
                messages[-1]['content'] += SIMULATOR_CONTRACT
            row = {'call': state['calls'], 'role': role, **state['context'], 'messages': messages}
            tick = time.monotonic()
            try:
                response = client.chat.completions.create(
                    model=settings['DEEPSEEK_MODEL'], messages=messages,
                    temperature=kwargs.get('temperature', 1.0), max_tokens=kwargs.get('max_tokens', 1024),
                    extra_body={'thinking': {'type': 'disabled'}},
                    **({'response_format': {'type': 'json_object'}} if role in {'simulated_user', 'judge'} else {}),
                )
            except APIError as error:
                row['error'] = type(error).__name__
                raise RuntimeError(f'API {type(error).__name__}; HTTP {getattr(error, "status_code", "unknown")}') from None
            except Exception as error:  # timeouts and connection errors
                row['error'] = type(error).__name__
                raise RuntimeError(f'API request failed: {type(error).__name__}') from None
            else:
                content = response.choices[0].message.content
                row.update(reported_model=response.model, response=content,
                           finish_reason=response.choices[0].finish_reason,
                           usage=response.usage.model_dump() if response.usage else {})
                if role == 'simulated_user':
                    try:
                        payload = json.loads(content)
                        assert isinstance(payload, dict) and all(field in payload for field in
                            ('reasoning', 'draft_answer', 'should_terminate', 'response'))
                    except (ValueError, TypeError, AssertionError):
                        row['error'] = 'SimulatorProtocol'
                        raise RuntimeError('Simulator output protocol failed') from None
                return response
            finally:
                row['elapsed_seconds'] = round(time.monotonic() - tick, 3)
                with open(log_path, 'a', encoding='utf-8') as stream:
                    stream.write(json.dumps(row, ensure_ascii=False) + '\n')
        return complete

    model_name = 'deepseek/' + model
    evaluator = ConversationEvaluator('logiqa', num_retries=1, model_name=model_name)
    status = 'complete'
    try:
        with patch.object(collaborator_module, 'llm_completion', adapter('collaborator_and_memory')), \
             patch.object(user_module, 'llm_completion', adapter('simulated_user')), \
             patch.object(evaluator_module, 'completion', adapter('judge')):
            for user_index, profile in enumerate(profiles):
                if run_user(folder, user_index, profile, samples, description, mechanisms, model_name,
                            evaluator, state) == 'stopped':
                    status = 'stopped_budget'
                    break
    except KeyboardInterrupt:
        status = 'interrupted'
        raise
    finally:
        invocation.update(ended=datetime.now().isoformat(timespec='seconds'), status=status,
                          stop_reason=state['stop'], api_calls=state['calls'] - prior_calls,
                          elapsed_seconds=round(time.monotonic() - started, 2))
        write_json(folder / 'config.json', config)
        summary = experiment_summary.summarize(folder)
        summary['run_status'] = status
        write_json(folder / 'summary.json', summary)
        print(json.dumps(experiment_summary.headline(summary), ensure_ascii=False), flush=True)


def run_user(folder, user_index, profile, samples, description, mechanisms, model_name, evaluator, state):
    path = folder / 'users' / f'user_{user_index:02d}.json'
    record = read_json(path) if path.exists() else {
        'user_index': user_index, 'profile': profile, 'notes': '', 'next_session': 0,
        'sessions': [], 'session_records': []}
    generator = ConversationGenerator(user_task_description=description, user_persona=profile['persona'],
        user_preferences='\n'.join(f'{i+1}. {p}' for i, p in enumerate(profile['preferences'])),
        max_turns=MAX_TURNS, with_proper_scaffolding=True, num_retries=SESSION_ATTEMPTS, batch_size=1,
        user_model_name=model_name, collaborator_model_name=model_name,
        mechanisms=mechanisms, evidence_source=EVIDENCE_SOURCE)
    for index in range(record['next_session'], len(samples)):
        print(f'USER {user_index} SESSION {index+1}/{len(samples)}; notes present: {bool(record["notes"])}', flush=True)
        outcome = run_session(index, samples[index], record, generator, mechanisms, model_name, evaluator, state, user_index)
        if outcome == 'stopped':
            return 'stopped'  # the interrupted session is not saved and reruns on --resume
        record['next_session'] = index + 1
        write_json(path, record)
    return 'done'


def run_session(index, sample, record, generator, mechanisms, model_name, evaluator, state, user_index):
    notes = record['notes']
    tick, calls_before = time.monotonic(), state['calls']
    entry = {'session_index': index, 'notes_before_chars': len(notes)}
    state['context'] = {'user': user_index, 'session': index, 'phase': 'conversation'}
    agent = CollaboratorAgent(model_name=model_name, agent_notes=notes, mechanisms=mechanisms,
                              evidence_source=EVIDENCE_SOURCE, with_proper_scaffolding=True,
                              num_retries=COLLABORATOR_RETRIES)
    result = generator.generate_conversation_with_reflective_agent(sample, agent)
    if state['stop']:
        return 'stopped'
    entry['attempts'] = generator.attempt_log
    if result is None:
        entry.update(status='failed', memory_update='not_run', judge='not_run')
    else:
        entry['status'] = 'completed'
        result['notes_before'] = notes
        result['session_index'] = index
        state['context'] = {'user': user_index, 'session': index, 'phase': 'memory_update'}
        try:
            updated = agent.update_session_notes(notes, result)
            error = None if updated and isinstance(updated.get('agent_notes'), str) else 'no notes returned'
        except Exception as caught:  # identical rule for both groups
            updated, error = None, f'{type(caught).__name__}: {str(caught)[:300]}'
            if state['stop']:
                return 'stopped'
        if error is None:
            result['agent_notes'] = updated
            record['notes'] = updated['agent_notes']
            entry['memory_update'] = 'ok'
        else:
            result['agent_notes'] = {'agent_notes': notes, 'memory_update_failed': error}
            entry['memory_update'] = 'failed'
            entry['memory_update_error'] = error
        state['context'] = {'user': user_index, 'session': index, 'phase': 'judge'}
        judge_errors = []
        for _ in range(JUDGE_ATTEMPTS):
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
    entry['elapsed_seconds'] = round(time.monotonic() - tick, 2)
    entry['api_calls'] = state['calls'] - calls_before
    record['session_records'].append(entry)
    state['context'] = {}
    print(f'  -> {entry["status"]}; attempts={len(entry["attempts"])}; memory={entry["memory_update"]}; '
          f'judge={entry["judge"]}; calls={entry["api_calls"]}', flush=True)
    return entry['status']


if __name__ == '__main__':
    main()
