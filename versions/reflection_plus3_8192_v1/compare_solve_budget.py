"""Read +3 2048 and +3 8192 results; write a NEW budget diagnostic table, no API calls."""
import argparse
from pathlib import Path
import parallel_summary
from parallel_runtime import read_json, write_json

MATCH = ('dataset', 'samples_sha256', 'profiles_sha256', 'session_count', 'user_indices', 'user_ids',
         'model_all_roles', 'api_base', 'thinking', 'max_turns', 'session_attempts', 'judge_attempts',
         'collaborator_retries', 'api_transport_retries', 'default_collaborator_max_tokens',
         'max_user_workers', 'api_concurrency', 'mechanisms')


def compare_budget(old_dir, new_dir, out):
    old_dir, new_dir, out = map(Path, (old_dir, new_dir, out))
    configs = [read_json(p / 'config.json') for p in (old_dir, new_dir)]
    if any(c.get('group') != 'reflection_plus_3' or c.get('mechanisms') != ['twostage'] for c in configs):
        raise RuntimeError('Both inputs must be +3 only.')
    if [c.get('internal_solve_max_tokens') for c in configs] != [2048, 8192]:
        raise RuntimeError('Expected old solve=2048 and new solve=8192.')
    bad = [k for k in MATCH if configs[0].get(k) != configs[1].get(k)]
    if bad:
        raise RuntimeError(f'Budget diagnostic input mismatch: {bad}')
    from run_reflection_plus3_mathhard import finish_by_stage
    rows = []
    lines = ['# Reflection＋③：内部求解预算诊断', '',
        '| 方法 | 答对／计划 | 未完成 | 平均提醒次数 | 平均消息数 |', '|---|---|---|---|---|']
    for budget, folder in ((2048, old_dir), (8192, new_dir)):
        summary = parallel_summary.summarize(folder)
        c, m = summary['counts'], summary['metrics']
        if c['pending']:
            raise RuntimeError('Run has pending sessions; report completion before comparison.')
        n, d = m['success_rate_planned']['numerator'], m['success_rate_planned']['denominator']
        def fmt(metric):
            v, count = metric['numerator'], metric['denominator']
            return '--' if not count else f'{v/count:.3f} ({v:g}/{count:g})'
        label = f'Reflection＋③（solve {budget}）'
        lines.append(f'| {label} | {100*n/d:.1f}% ({n:g}/{d:g}) | {c["failed"] + c["pending"]} | '
                     f'{fmt(m["corrections_mean"])} | {fmt(m["messages_mean"])} |')
        rows.append({'method': label, 'folder': str(folder), 'summary': summary,
                     'calls_by_stage': finish_by_stage(folder), 'internal_solve_max_tokens': budget})
    lines += ['', '两组只计划改变内部求解的输出上限2048→8192；原有上下文预留逻辑会相应预留8192输出空间。',
        '其余调用上限仍2048；并未增加提示词、重试、复核或回退机制。新旧源码差异另见预算变更记录。',
        '这是预算诊断，不能把与其他2048方法的差异全部归因于③。两轮独立运行，存在随机性。',
        '平均提醒和消息数仅统计完成会话；完成集合不同时不可直接当作交互改善。', '',
        '| 求解预算 | solve调用／截断 | API调用 | 总tokens | 墙钟秒 |', '|---|---|---|---|---|']
    for row in rows:
        s, stages = row['summary'], row['calls_by_stage']
        solve = stages.get('solve', {})
        lines.append(f'| {row["internal_solve_max_tokens"]} | {solve.get("calls",0)} / {solve.get("length",0)} | '
                     f'{s["cost"]["api_calls_total"]} | {s["cost"]["tokens"].get("total_tokens",0)} | '
                     f'{s["cost"]["invocation_seconds_total"]} |')
    out.mkdir(parents=True, exist_ok=True)
    write_json(out / 'comparison_solve_budget.json', {'groups': rows, 'matched_fields': MATCH,
                                                   'equal_budget_method_comparison': False})
    (out / 'comparison_solve_budget.md').write_text('\n'.join(lines)+'\n', encoding='utf-8')
    print(f'BUDGET_COMPARISON={out / "comparison_solve_budget.md"}', flush=True)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--old-dir', type=Path, required=True)
    p.add_argument('--new-dir', type=Path, required=True)
    p.add_argument('--out', type=Path, required=True)
    a = p.parse_args()
    compare_budget(a.old_dir, a.new_dir, a.out)
