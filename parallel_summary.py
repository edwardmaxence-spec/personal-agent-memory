"""Reuse v4 metric definitions, without loading every API prompt/reply into RAM."""
import json
from pathlib import Path
from unittest.mock import patch

import experiment_summary as original
from parallel_runtime import read_json


def load_compact(folder):
    folder = Path(folder)
    config = read_json(folder / 'config.json')
    users = [read_json(path) for path in sorted((folder / 'users').glob('user_*.json'))]
    calls = []
    path = folder / 'api_calls.jsonl'
    if path.exists():
        with path.open(encoding='utf-8') as stream:
            for number, line in enumerate(stream, 1):
                try:
                    row = json.loads(line)
                except ValueError:
                    raise RuntimeError(f'Invalid API log row {number}; preserve and inspect before continuing.') from None
                item = {'role': row['role'], 'usage': row.get('usage', {}),
                        'finish_reason': row.get('finish_reason'),
                        'http_status': row.get('http_status')}
                if 'error' in row:
                    item['error'] = row['error']
                calls.append(item)
    return config, users, calls


def summarize(folder):
    # Called by the coordinator ONLY after workers have all stopped. Never patch per worker.
    with patch.object(original, '_load', load_compact):
        result = original.summarize(folder)
    _, _, calls = load_compact(folder)
    result['transport'] = {
        'truncated_outputs': sum(c.get('finish_reason') == 'length' for c in calls),
        'http_429': sum(c.get('http_status') == 429 for c in calls),
        'note': 'Session seconds are summed worker time, NOT wall-clock time in a parallel run.'}
    return result


def compare(base_dir, full_dir, out):
    import compare_runs
    # compare_runs imported the same experiment_summary module as original.
    # Keep these read-only metric definitions; use compact loading during final comparison.
    with patch.object(original, '_load', load_compact):
        base, full, paired, problems = compare_runs.compare(base_dir, full_dir)
    base_config = read_json(Path(base_dir) / 'config.json')
    full_config = read_json(Path(full_dir) / 'config.json')
    for key in ('dataset', 'code_sha256', 'source_commit', 'source_cache',
                'max_user_workers', 'api_concurrency'):
        if base_config.get(key) != full_config.get(key):
            problems.append(f'{key} differs between groups')
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    text = compare_runs.table(base, full, paired, problems)
    from parallel_runtime import write_json
    (out / 'comparison.md').write_text(
        '# MATH-Hard：原版Reflection vs 三机制完整方法\n\n'
        '两组各N用户×S会话，同一用户顺序运行、不同用户并行。\n'
        'baseline回答与full内部求解的单次输出上限均为2048 token；多阶段总调用预算仍不同。\n'
        '并发时session_seconds_total为累积工作时间，墙钟时间看invocation_seconds_total。\n\n'
        + text, encoding='utf-8')
    write_json(out / 'comparison.json', {'baseline': base, 'full': full,
                                        'paired': paired, 'problems': problems})
    return problems
