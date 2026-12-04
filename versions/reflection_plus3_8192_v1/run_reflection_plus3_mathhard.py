"""MATH-Hard Reflection+3 only: original Reflection system, reply step replaced by mechanism 3.

Mechanisms: twostage ON; contrast (1) and boundary (2) fixed OFF. Each assistant reply: task view
(public conversation, no notes) -> solve (task excerpts only, no notes/preferences, 8192 cap) ->
answer locked for THIS reply only -> note selection -> preference-guided rewrite with [[LOCKED]].
The post-session note update is the original Reflection summary (update_agent_notes), unchanged.
No cross-turn answer lock, no answer recheck, no fallback to the baseline reply.

There is no --group, --mechanism or --evidence-source option. Everything else (users, questions,
deepseek-flash for all roles, thinking disabled, 2048 non-solve ceiling (solve-only 8192), session/judge attempts,
transport, judge) is the same code path as run_mathhard_parallel.py.

The baseline is NOT rerun. The completed MATH-Hard 5x20 baseline group is reused: before any model
request this script checks that its config matches the inputs of this run, then records the
baseline's code hash next to this version's hash and the file-level differences from the baseline
snapshot (副本来源记录.json). After a complete run it writes comparison_vs_baseline.md/json, including
a record-only count of collaborator calls that hit the output limit (finish_reason=length) per step.

Claude wrote this file without executing it; DS runs checks and experiments.
"""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import sys
from unittest.mock import patch
from urllib.parse import urlparse

import run_mathhard_parallel as runner
import collaborativeagents
import compare_runs
import parallel_summary
from parallel_runtime import read_json, write_json
from collaborativeagents.twostage import SOLVE_MAX_TOKENS

ROOT = Path(__file__).resolve().parent
legacy = runner.legacy
GROUP = 'reflection_plus_3'
MECHANISMS = ('twostage',)
OFF = ('contrast', 'boundary')
DEFAULT_BASELINE = Path('D:/Research/MultiSessionCollab-mathhard-parallel-v2-2048/outputs/experiments/mathhard_main5x20_dual_2048_20261203/baseline')
SNAPSHOT_RECORD = ROOT / '副本来源记录.json'
EXCLUDED_PARTS = {'outputs', '.venv', '__pycache__', '.git', '.pytest_cache', 'collaborativeagents.egg-info'}
# Keys that must equal the reused baseline's config, otherwise the comparison is invalid.
MUST_MATCH = ('dataset', 'source_cache', 'sample_order', 'session_count', 'user_indices', 'user_ids',
              'samples_sha256', 'profiles_sha256', 'model_all_roles', 'api_base', 'thinking',
              'max_turns', 'session_attempts', 'judge_attempts', 'collaborator_retries',
              'api_transport_retries', 'default_collaborator_max_tokens', 'source_commit')
BEHAVIOR_NOTE = ('Mechanism 3 budget diagnostic: only the solve cap is raised from 2048 to 8192; existing TASK_VIEW, SOLVE, PRESENT '
                 'prompts, parsing, 3-attempt structured retries, [[LOCKED]] slot, conflict check (A-D letters '
                 'only, so it never fires on MATH-Hard numeric answers), fallback="draft" (the solve '
                 'explanation + locked answer, not the baseline reply). Solve uses 8192 tokens per call; other '
                 'calls remain 2048. This differs from the original Reflection and +3 2048 budgets. '
                 'A truncated solve can still lose its final JSON line and fail the session. '
                 'Notes: original Reflection summary after each session; notes are NOT visible to task view '
                 'or solve, only to note selection and the rewrite. Answer locked within one reply only.')
# First-message prefixes of collaborator-side prompts (record-only stage label for truncation counts).
STAGE_PREFIXES = (('Solve the task using', 'solve'), ('Prepare a task-only view', 'task_view'),
                  ('Rewrite the supplied draft', 'present'), ('You are a preprocessing agent', 'note_selection'),
                  ('You are a collaborative AI agent learning', 'memory_update'),
                  ('You are a collaborative AI agent helping users', 'baseline_answer'),
                  ('You are an AI agent helping users', 'baseline_answer'))


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--users', type=int, default=5)
    parser.add_argument('--sessions', type=int, default=20)
    parser.add_argument('--user-workers', type=int, default=5)
    parser.add_argument('--api-concurrency', type=int, default=10)
    parser.add_argument('--env-file', type=Path, required=True)
    parser.add_argument('--run-name', required=True)
    parser.add_argument('--output-root', type=Path, default=ROOT / 'outputs' / 'experiments')
    parser.add_argument('--baseline-dir', type=Path, default=DEFAULT_BASELINE,
                        help='completed baseline group directory to reuse (not rerun)')
    parser.add_argument('--max-api-calls', type=int, help='Total including earlier invocations')
    parser.add_argument('--max-hours', type=float, default=24)
    parser.add_argument('--request-timeout', type=float, default=120)
    parser.add_argument('--progress-seconds', type=float, default=15)
    parser.add_argument('--prepare-only', action='store_true', help='Load/cache inputs, no model API calls')
    parser.add_argument('--resume', action='store_true')
    args = parser.parse_args(argv)
    # Same validation as run_mathhard_parallel.parse_args.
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


def file_sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def version_differences(snapshot_hash):
    """File-level differences between this version and the baseline snapshot record (record only)."""
    record = read_json(SNAPSHOT_RECORD)
    listed = {entry['path']: entry['sha256'] for entry in record['files']}
    changed, removed = [], []
    for path, expected in sorted(listed.items()):
        current = ROOT / path
        if not current.exists():
            removed.append(path)
        elif file_sha256(current) != expected:
            changed.append({'path': path, 'snapshot_sha256': expected, 'current_sha256': file_sha256(current)})
    added = sorted(p.relative_to(ROOT).as_posix() for p in ROOT.rglob('*') if p.is_file()
                   and not EXCLUDED_PARTS.intersection(p.relative_to(ROOT).parts)
                   and p.suffix != '.pyc' and p.name != '.env'
                   and p.relative_to(ROOT).as_posix() not in listed)
    return {'snapshot_record': SNAPSHOT_RECORD.name,
            'snapshot_source_commit': record.get('source_git_commit'),
            'snapshot_python_sha256': record.get('source_python_sha256'),
            'this_version_python_sha256': snapshot_hash,
            'changed_files': changed, 'added_files': added, 'removed_files': removed}


def check_baseline(baseline_dir, expected):
    """Stop before any model request if the reused baseline is not comparable."""
    config_path = baseline_dir / 'config.json'
    if not config_path.exists():
        raise RuntimeError(f'Reused baseline config not found: {config_path}; no request sent.')
    saved = read_json(config_path)
    if saved.get('group') != 'baseline' or saved.get('mechanisms') != []:
        raise RuntimeError('Reused directory is not the all-mechanisms-off baseline group; no request sent.')
    mismatched = [key for key in MUST_MATCH if saved.get(key) != expected[key]]
    if mismatched:
        raise RuntimeError(f'Reused baseline differs from this run in {mismatched}; no request sent.')
    summary_path = baseline_dir / 'summary.json'
    summary = read_json(summary_path) if summary_path.exists() else {}
    return {'directory': str(baseline_dir), 'group': saved['group'], 'method': saved.get('method'),
            'code_sha256': saved.get('code_sha256'), 'git_head': saved.get('git_head'),
            'source_commit': saved.get('source_commit'),
            'max_user_workers': saved.get('max_user_workers'), 'api_concurrency': saved.get('api_concurrency'),
            'run_status': summary.get('run_status'), 'counts': summary.get('counts'),
            'rerun': False, 'checked_equal_keys': list(MUST_MATCH)}


def stage_of(row):
    messages = row.get('messages') or [{}]
    first = (messages[0] or {}).get('content') or ''
    for prefix, stage in STAGE_PREFIXES:
        if first.startswith(prefix):
            return stage
    return 'other'


def finish_by_stage(folder):
    """Record only: collaborator-side calls per step and how many hit the output limit."""
    counts = {}
    path = Path(folder) / 'api_calls.jsonl'
    if not path.exists():
        return counts
    with path.open(encoding='utf-8') as stream:
        for number, line in enumerate(stream, 1):
            try:
                row = json.loads(line)
            except ValueError:
                raise RuntimeError(f'Invalid API log row {number} in {path}') from None
            if row.get('role') != 'collaborator_and_memory':
                continue
            item = counts.setdefault(stage_of(row), Counter())
            item['calls'] += 1
            item['length'] += row.get('finish_reason') == 'length'
    return {stage: dict(item) for stage, item in sorted(counts.items())}


def compare_with_baseline(baseline_dir, plus_dir, out):
    """Same metric code as compare_runs; labels and expected version differences made explicit."""
    with patch.object(parallel_summary.original, '_load', parallel_summary.load_compact):
        base, plus, paired, problems = compare_runs.compare(baseline_dir, plus_dir)
    expected_prefixes = ('git_head differs', 'group labels are')
    expected = [p for p in problems if p.startswith(expected_prefixes)]
    problems = [p for p in problems if not p.startswith(expected_prefixes)]
    base_config, plus_config = read_json(Path(baseline_dir) / 'config.json'), read_json(Path(plus_dir) / 'config.json')
    if base_config.get('code_sha256') != plus_config.get('code_sha256'):
        expected.append(f"code_sha256 differs (reused baseline): {base_config.get('code_sha256')} vs "
                        f"{plus_config.get('code_sha256')}")
    expected.append('BUDGET DIAGNOSTIC: baseline default reply=2048; +3 internal solve=8192, other calls=2048. '
                    'This is not an equal-budget method comparison.')
    operational = [f'{key}: {base_config.get(key)} vs {plus_config.get(key)}'
                   for key in ('max_user_workers', 'api_concurrency')
                   if base_config.get(key) != plus_config.get(key)]
    truncation = {'baseline': finish_by_stage(baseline_dir), 'reflection_plus_3': finish_by_stage(plus_dir)}
    paired = {('plus3_only' if k == 'full_only' else k): v for k, v in paired.items()}
    text = compare_runs.table(base, plus, {**paired, 'full_only': paired['plus3_only']}, problems)
    for old, new in (('完整版本（①②③）', 'Reflection＋③'), ('完整版本', 'Reflection＋③'), ('| 完整 |', '| ＋③ |'), (' / full ', ' / ＋③ ')):
        text = text.replace(old, new)
    header = ['# MATH-Hard：原版 Reflection（复用已完成结果）vs Reflection＋③', '',
              '①② 关闭。baseline 未重跑，下列版本差异为预期差异：'] + [f'- {e}' for e in expected]
    if operational:
        header += ['', '运行设置差异（不改变方法，但需在汇报中注明）：'] + [f'- {o}' for o in operational]
    header += ['', BEHAVIOR_NOTE, '',
               '平均纠正（提醒）次数和平均消息数只以完成的会话为分母。两组完成的会话不同（＋③ 的失败会话不计入），'
               '若＋③ 失败较多，这两项较低不能单独说明交互改善，需结合失败数和“答对 / 计划会话”一起看。', '',
               '## 输出达到上限的调用（只做记录，finish_reason=length）', '',
               '| 组 | 步骤 | 调用数 | 达到上限 |', '|---|---|---|---|']
    for name, stages in (('原版', truncation['baseline']), ('＋③', truncation['reflection_plus_3'])):
        for stage, item in stages.items():
            header.append(f"| {name} | {stage} | {item.get('calls', 0)} | {item.get('length', 0)} |")
    header += ['', '原版回答不需要读取 JSON，截断只让回复不完整；＋③ 求解截断会丢失末尾 JSON，可导致重试和会话失败。',
               '并发时 session_seconds_total 为累积工作时间。', '', '']
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    (out / 'comparison_vs_baseline.md').write_text('\n'.join(header) + text, encoding='utf-8')
    write_json(out / 'comparison_vs_baseline.json', {
        'baseline': base, 'reflection_plus_3': plus, 'paired': paired, 'problems': problems,
        'expected_version_differences': expected, 'operational_differences': operational,
        'collaborator_calls_by_stage': truncation})
    return problems


def main(argv=None):
    args = parse_args(argv)
    if runner.GROUPS[GROUP] != MECHANISMS or set(OFF) & set(runner.GROUPS[GROUP]):
        raise RuntimeError('Reflection+3 group must be twostage only; no request sent.')
    # Same pre-request checks as run_mathhard_parallel.main.
    if Path(collaborativeagents.__file__).resolve().parent.parent != ROOT:
        raise RuntimeError('Wrong collaborativeagents import; use this version as working directory.')
    runner.check_source_snapshot()
    if SOLVE_MAX_TOKENS != 8192:
        raise RuntimeError('This diagnostic version requires SOLVE_MAX_TOKENS=8192; no request sent.')
    settings = runner.dotenv_values(args.env_file)
    base = (settings.get('DEEPSEEK_API_BASE') or '').rstrip('/')
    model = settings.get('DEEPSEEK_MODEL') or ''
    if urlparse(base).hostname != 'api.deepseek.com' or urlparse(base).scheme != 'https':
        raise RuntimeError('Expected official DeepSeek HTTPS endpoint; no request sent.')
    if model != 'deepseek-flash' or not settings.get('DEEPSEEK_API_KEY'):
        raise RuntimeError('Expected deepseek-flash and configured key; no request sent.')
    settings['DEEPSEEK_API_BASE'] = base
    data, description = runner.run.load_dataset(runner.DATASET, 20)
    samples = data[:args.sessions]
    profiles = runner.run.load_user_profiles()[:args.users]
    if len(samples) != args.sessions or len(profiles) != args.users:
        raise RuntimeError('Not enough cached samples or user profiles; do not silently shrink the run.')
    expected = {'dataset': runner.DATASET, 'source_cache': 'math_hard/testset_size20_seed42.json',
                'sample_order': 'first S of shared seed42 size20 cache', 'session_count': args.sessions,
                'user_indices': list(range(args.users)), 'user_ids': [p['i'] for p in profiles],
                'samples_sha256': legacy.sha(samples), 'profiles_sha256': legacy.sha(profiles),
                'model_all_roles': settings['DEEPSEEK_MODEL'], 'api_base': base, 'thinking': 'disabled',
                'max_turns': legacy.MAX_TURNS, 'session_attempts': legacy.SESSION_ATTEMPTS,
                'judge_attempts': legacy.JUDGE_ATTEMPTS, 'collaborator_retries': legacy.COLLABORATOR_RETRIES,
                'api_transport_retries': 0, 'default_collaborator_max_tokens': 2048,
                'source_commit': runner.SOURCE_COMMIT}
    baseline_dir = args.baseline_dir.resolve()
    baseline = check_baseline(baseline_dir, expected)
    snapshot_hash = runner.code_hash()
    differences = version_differences(snapshot_hash)
    differences['baseline_code_sha256'] = baseline['code_sha256']
    differences['baseline_matches_snapshot_python'] = baseline['code_sha256'] == differences['snapshot_python_sha256']
    extra = {'baseline_reference': baseline, 'version_vs_baseline_snapshot': differences,
             'mechanisms_fixed_off': list(OFF), 'behavior_note': BEHAVIOR_NOTE,
             'experiment_type': 'solve_budget_diagnostic',
             'budget_diagnostic': {'reference_solve_max_tokens': 2048, 'solve_max_tokens': 8192,
                                   'other_calls_max_tokens': 2048, 'equal_budget_comparison': False},
             'evidence_source_note': 'None: mechanism 3 alone uses no feedback evidence (no annotation, no pairs). '
                                     'baseline/full configs are unchanged.',
             'memory_update': 'original Reflection update_agent_notes (unchanged)',
             'answer_lock_scope': 'within one assistant reply; every new user turn is solved afresh',
             'record_only_fields': {
                 'comparison collaborator_calls_by_stage': 'per-step call and finish_reason=length counts '
                                                           'from api_calls.jsonl; read after the run, never sent '
                                                           'to a model'}}
    status = runner.run_group(args, GROUP, settings, samples, profiles, description, snapshot_hash,
                              extra_config=extra)
    if status not in ('complete', 'prepared'):
        print(f'STOPPED at {GROUP}: {status}; comparison not written.', flush=True)
        return 2
    if not args.prepare_only:
        root = args.output_root / args.run_name
        problems = compare_with_baseline(baseline_dir, root / GROUP, root)
        print(f'COMPARISON={root / "comparison_vs_baseline.md"}; comparability_warnings={len(problems)}', flush=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
