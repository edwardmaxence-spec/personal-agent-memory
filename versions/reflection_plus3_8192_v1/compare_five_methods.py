"""Read five finished MATH-Hard groups and write a NEW five-method table; no model calls.

No Memory | original Reflection | Reflection+1 | Reflection+2 | Reflection+3.
Every group is summarized with THIS version's parallel_summary/experiment_summary, so all five use
the same metric definitions. Group directories are only read; output goes to --out.

Claude wrote this file without executing it; DS runs it after Reflection+3 completes.
"""
import argparse
from pathlib import Path

import parallel_summary
from parallel_runtime import read_json, write_json

GROUPS = (('No Memory', 'no_memory_dir', 'no_memory', None),
          ('原版 Reflection', 'baseline_dir', 'baseline', []),
          ('Reflection＋①', 'plus1_dir', 'reflection_plus_1', ['contrast']),
          ('Reflection＋②', 'plus2_dir', 'reflection_plus_2', ['boundary']),
          ('Reflection＋③', 'plus3_dir', 'reflection_plus_3', ['twostage']))
# Same inputs and fixed settings: a mismatch stops the report. source_cache is a free-text label
# (No Memory words it differently); the question content itself is enforced by samples_sha256.
SAME_INPUT = ('dataset', 'samples_sha256', 'profiles_sha256', 'session_count',
              'user_indices', 'user_ids', 'model_all_roles', 'api_base', 'thinking', 'max_turns',
              'session_attempts', 'judge_attempts', 'collaborator_retries', 'api_transport_retries',
              'default_collaborator_max_tokens')
# Operational settings: reported, not enforced (they do not change the method).
OPERATIONAL = ('max_user_workers', 'api_concurrency', 'code_sha256', 'internal_solve_max_tokens')


def rate(metric, percent=False):
    n, d = metric['numerator'], metric['denominator']
    value = '--' if not d else (f'{100 * n / d:.1f}%' if percent else f'{n / d:.3f}')
    return f'{value} ({n:g}/{d:g})'


def compare_five(dirs, out):
    loaded = []
    for label, key, group, mechanisms in GROUPS:
        folder = Path(dirs[key])
        config = read_json(folder / 'config.json')
        if config.get('group') != group:
            raise RuntimeError(f'{label}: expected group {group}, found {config.get("group")} in {folder}')
        if mechanisms is not None and config.get('mechanisms') != mechanisms:
            raise RuntimeError(f'{label}: expected mechanisms {mechanisms}, found {config.get("mechanisms")}')
        if group == 'no_memory' and config.get('cross_session_memory') is not False:
            raise RuntimeError('No Memory configuration missing or wrong.')
        loaded.append((label, folder, config))
    reference = loaded[0][2]
    for key in SAME_INPUT:
        differing = [label for label, _, config in loaded if config.get(key) != reference.get(key)]
        if differing:
            raise RuntimeError(f'Five-method input mismatch on {key}: {differing}; no report written.')
    operational = {key: {label: config.get(key) for label, _, config in loaded} for key in OPERATIONAL}

    rows = []
    lines = ['# MATH-Hard：五种方法（每组 5 用户 × 20 题）', '',
             '| 方法 | 答对／计划 | 未完成 | 平均提醒次数 | 平均消息数 |', '|---|---|---|---|---|']
    for label, folder, config in loaded:
        summary = parallel_summary.summarize(folder)
        c, m = summary['counts'], summary['metrics']
        unfinished = c['failed'] + c['pending']
        rows.append({'method': label, 'folder': str(folder), 'completed': c['completed'],
                     'failed': c['failed'], 'pending': c['pending'], 'unfinished': unfinished,
                     'success_rate_planned': m['success_rate_planned'],
                     'corrections_mean': m['corrections_mean'], 'messages_mean': m['messages_mean'],
                     'summary': summary})
        lines.append(f'| {label} | {rate(m["success_rate_planned"], True)} | {unfinished}'
                     f'（失败 {c["failed"]}，未运行 {c["pending"]}） | {rate(m["corrections_mean"])} | '
                     f'{rate(m["messages_mean"])} |')
    lines += ['',
              '- 答对／计划：失败、未运行、未评分的会话都算答错，分母为计划会话数。',
              '- 平均提醒次数（enforce_preferences=True 的用户轮数）和平均消息数（含开场白）**只以完成的会话为分母**，'
              '括号内为（分子/分母）。各组完成的会话集合不同，失败的会话不计入这两项。',
              '- 因此，失败较多的组（例如求解截断导致失败的会话）在这两项上可能因为样本不同而偏低或偏高；'
              '**不能仅凭这两项较低就认为交互改善**，须结合“未完成”和“答对／计划”一起解读。',
              '- 各组使用相同用户与题目、相同模型、关闭thinking、默认非求解输出2048、相同会话/评分重试；内部求解额度另见下方。'
              '指标均由本版本的 experiment_summary.py 定义计算。',
              '- 各组不是同时运行：原版 Reflection 为复用的已完成结果，其他组分别在之后运行。',
              '- No Memory 无跨会话笔记；＋①、＋② 只替换会后笔记更新；＋③ 只替换回复流程，会后仍是原版 Reflection 总结。',
              '- 样本量小（每组 100 场），差异可能只是随机波动。', '',
              '运行设置及预算（internal_solve_max_tokens=8192时属于预算诊断，不能视为相同预算的主比较）：']
    for key, values in operational.items():
        lines.append(f'- {key}: ' + '；'.join(f'{label} = {value}' for label, value in values.items()))
    lines.append('')
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    write_json(out / 'comparison_five.json', {'groups': rows, 'matched_config_fields': list(SAME_INPUT),
                                             'operational_settings': operational})
    (out / 'comparison_five.md').write_text('\n'.join(lines), encoding='utf-8')
    print(f'FIVE_METHOD_COMPARISON={out / "comparison_five.md"}', flush=True)
    return rows


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for _, key, _, _ in GROUPS:
        parser.add_argument('--' + key.replace('_', '-'), type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args(argv)
    compare_five({key: getattr(args, key) for _, key, _, _ in GROUPS}, args.out)


if __name__ == '__main__':
    main()
