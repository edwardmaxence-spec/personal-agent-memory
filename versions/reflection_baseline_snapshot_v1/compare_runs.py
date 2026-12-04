"""Side-by-side table: original Reflection (baseline) vs full version, with denominators.

Usage: python compare_runs.py <baseline_dir> <full_dir> [--out <dir>]
Writes comparison.md and comparison.json (default: next to the two group directories).
"""
import argparse
import json
from pathlib import Path

import experiment_summary as es


def _fmt(metric, percent=False):
    value = metric['value']
    if value is None:
        return f"n/a ({metric['numerator']:g}/{metric['denominator']})"
    shown = f'{value * 100:.1f}%' if percent else f'{value:.3f}'
    return f"{shown} ({metric['numerator']:g}/{metric['denominator']})"


def compare(base_dir, full_dir):
    base, full = es.summarize(base_dir), es.summarize(full_dir)
    problems = []
    for key in ('users', 'sessions_per_user'):
        if base[key] != full[key]:
            problems.append(f'{key} differs: {base[key]} vs {full[key]}')
    base_cfg = json.loads((Path(base_dir) / 'config.json').read_text(encoding='utf-8'))
    full_cfg = json.loads((Path(full_dir) / 'config.json').read_text(encoding='utf-8'))
    for key in ('samples_sha256', 'profiles_sha256', 'model_all_roles', 'thinking', 'max_turns',
                'session_attempts', 'judge_attempts', 'git_head'):
        if base_cfg.get(key) != full_cfg.get(key):
            problems.append(f'{key} differs: {base_cfg.get(key)} vs {full_cfg.get(key)}')
    if base['group'] != 'baseline' or full['group'] != 'full':
        problems.append(f"group labels are {base['group']} / {full['group']}")

    b, f = es.scores(base_dir), es.scores(full_dir)
    shared = sorted(set(b) & set(f))
    paired = {'both_correct': sum(b[k] == 1 and f[k] == 1 for k in shared),
              'baseline_only': sum(b[k] == 1 and f[k] != 1 for k in shared),
              'full_only': sum(b[k] != 1 and f[k] == 1 for k in shared),
              'both_wrong': sum(b[k] != 1 and f[k] != 1 for k in shared), 'pairs': len(shared)}
    return base, full, paired, problems


def table(base, full, paired, problems):
    bc, fc = base['counts'], full['counts']
    bm, fm = base['metrics'], full['metrics']
    rows = [
        ('计划会话数 (用户 × 题)', bc['planned'], fc['planned']),
        ('完成的会话', bc['completed'], fc['completed']),
        ('失败的会话（3 次尝试都出错）', bc['failed'], fc['failed']),
        ('未运行的会话', bc['pending'], fc['pending']),
        ('需要重试的会话 / 重试后完成', f"{bc['sessions_needing_retry']} / {bc['completed_after_retry']}",
         f"{fc['sessions_needing_retry']} / {fc['completed_after_retry']}"),
        ('出错的会话尝试总数', bc['failed_session_attempts'], fc['failed_session_attempts']),
        ('评分失败', bc['judge_failed'], fc['judge_failed']),
        ('任务成功率（答对 / 已评分）', _fmt(bm['success_rate_judged'], True), _fmt(fm['success_rate_judged'], True)),
        ('任务成功率（答对 / 计划会话，失败算错）', _fmt(bm['success_rate_planned'], True), _fmt(fm['success_rate_planned'], True)),
        ('平均纠正次数（纠正总数 / 完成会话）', _fmt(bm['corrections_mean']), _fmt(fm['corrections_mean'])),
        ('平均消息数（含开场白，消息总数 / 完成会话）', _fmt(bm['messages_mean']), _fmt(fm['messages_mean'])),
        ('笔记更新失败（失败数 / 完成会话）', _fmt(bm['memory_update_failure_rate']), _fmt(fm['memory_update_failure_rate'])),
    ]
    for label in bm['corrections_by_position']:
        rows.append((f'  第 {label} 题的平均纠正次数', _fmt(bm['corrections_by_position'][label]),
                     _fmt(fm['corrections_by_position'].get(label, {'value': None, 'numerator': 0, 'denominator': 0}))))
    bk, fk = base['cost'], full['cost']
    rows += [
        ('API 调用总数（含被中断后重跑的）', bk['api_calls_total'], fk['api_calls_total']),
        ('每个计划会话的 API 调用', bk['api_calls_per_planned_session'], fk['api_calls_per_planned_session']),
        ('API 出错次数', bk['api_errors'], fk['api_errors']),
        ('总 tokens', bk['tokens'].get('total_tokens', 0), fk['tokens'].get('total_tokens', 0)),
        ('  输入 / 输出 tokens', f"{bk['tokens'].get('prompt_tokens', 0)} / {bk['tokens'].get('completion_tokens', 0)}",
         f"{fk['tokens'].get('prompt_tokens', 0)} / {fk['tokens'].get('completion_tokens', 0)}"),
        ('会话耗时合计（秒）', bk['session_seconds_total'], fk['session_seconds_total']),
        ('每个已保存会话的平均耗时（秒）', bk['seconds_per_saved_session'], fk['seconds_per_saved_session']),
    ]
    lines = ['# 原版 Reflection vs 完整版本（①②③）', '',
             f"代码版本：baseline {base['git_head'][:7]} / full {full['git_head'][:7]}；"
             f"{base['users']} 个用户 × {base['sessions_per_user']} 题。括号内为（分子/分母）。", '']
    if problems:
        lines += ['**警告：两组设置不一致，不能直接比较：**'] + [f'- {p}' for p in problems] + ['']
    lines += ['| 指标 | 原版 Reflection | 完整版本 |', '|---|---|---|']
    lines += [f'| {a} | {b} | {c} |' for a, b, c in rows]
    lines += ['', f"**同一用户同一题的配对结果**（两组都已评分的 {paired['pairs']} 对）：两组都对 {paired['both_correct']}，"
              f"只有原版对 {paired['baseline_only']}，只有完整版本对 {paired['full_only']}，两组都错 {paired['both_wrong']}。", '']
    lines += ['## 每个用户', '', '| 用户 | 组 | 完成/失败 | 答对/已评分 | 纠正 | 消息 |', '|---|---|---|---|---|---|']
    for name, summary in (('原版', base), ('完整', full)):
        for u in summary['per_user']:
            lines.append(f"| {u['user_index']} | {name} | {u['completed']}/{u['failed']} | {u['correct']:g}/{u['judged']} "
                         f"| {u['corrections']} | {u['messages']} |")
    if 'mechanism' in full:
        mech = full['mechanism']
        lines += ['', '## 完整版本的机制内部记录', '', f"分母说明：{mech['denominators']}", '',
                  '```json', json.dumps({k: v for k, v in mech.items() if k != 'denominators'},
                                        ensure_ascii=False, indent=2), '```']
    lines += ['', '指标定义见 experiment_summary.py 文件开头。样本量小时差异可能只是随机波动。']
    return '\n'.join(lines) + '\n'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('baseline_dir', type=Path)
    parser.add_argument('full_dir', type=Path)
    parser.add_argument('--out', type=Path)
    args = parser.parse_args()
    base, full, paired, problems = compare(args.baseline_dir, args.full_dir)
    out = args.out or args.baseline_dir.parent
    out.mkdir(parents=True, exist_ok=True)
    text = table(base, full, paired, problems)
    with open(out / 'comparison.md', 'w', encoding='utf-8') as stream:
        stream.write(text)
    with open(out / 'comparison.json', 'w', encoding='utf-8') as stream:
        json.dump({'baseline': base, 'full': full, 'paired': paired, 'problems': problems},
                  stream, ensure_ascii=False, indent=2)
    print(text)
    print(f'Written to {out}')


if __name__ == '__main__':
    main()
