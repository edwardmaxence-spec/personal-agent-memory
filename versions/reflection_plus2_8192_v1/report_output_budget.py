"""Read saved groups, report actual metrics and output budgets; no model calls."""
import argparse
from pathlib import Path
import parallel_summary
from parallel_runtime import read_json, write_json

MATCH = ('dataset', 'samples_sha256', 'profiles_sha256', 'session_count', 'user_indices', 'user_ids',
         'model_all_roles', 'api_base', 'thinking', 'max_turns', 'session_attempts', 'judge_attempts',
         'collaborator_retries', 'api_transport_retries')


def report(old_dir, new_dir, baseline_dir, no_memory_dir, out):
    old_dir, new_dir, baseline_dir, no_memory_dir, out = map(Path, (old_dir,new_dir,baseline_dir,no_memory_dir,out))
    old, new = read_json(old_dir/'config.json'), read_json(new_dir/'config.json')
    if old['group'] != new['group'] or old['mechanisms'] != new['mechanisms']:
        raise RuntimeError('Old and new methods differ.')
    if [old.get('default_collaborator_max_tokens'), new.get('default_collaborator_max_tokens')] != [2048,8192]:
        raise RuntimeError('Expected old assistant/memory=2048 and new=8192.')
    label = 'Reflection＋①' if new['mechanisms'] == ['contrast'] else 'Reflection＋②' if new['mechanisms'] == ['boundary'] else None
    if label is None:
        raise RuntimeError('Only +1 or +2 is allowed.')
    folders = [('No Memory',no_memory_dir), ('原版Reflection',baseline_dir),
               (label+'（2048）',old_dir), (label+'（8192）',new_dir)]
    configs = [read_json(p/'config.json') for _,p in folders]
    for key in MATCH:
        if any(c.get(key) != configs[0].get(key) for c in configs[1:]):
            raise RuntimeError(f'Input mismatch: {key}')
    if configs[0].get('cross_session_memory') is not False or configs[1].get('group') != 'baseline' or configs[1].get('mechanisms'):
        raise RuntimeError('Wrong No Memory or Reflection reference.')
    lines=['# MATH-Hard：5用户×20题，输出额度对比','',
        '| 方法 | 答对／计划 | 未完成 | 平均提醒次数 | 平均消息数 | 总Token |',
        '| :----: | :-------: | :-----: | :--------: | :-------: | --------: |']
    rows=[]
    for (name,folder),config in zip(folders,configs):
        s=parallel_summary.summarize(folder)
        c,m=s['counts'],s['metrics']
        if c['pending']:
            raise RuntimeError('Pending sessions; do not present as completed experiment.')
        n,d=m['success_rate_planned']['numerator'],m['success_rate_planned']['denominator']
        def fmt(metric):
            n,d=metric['numerator'],metric['denominator']
            return '--' if not d else f'{n/d:.3f} ({n:g}/{d:g})'
        tokens=s['cost']['tokens'].get('total_tokens',0)
        lines.append(f'| {name} | {n:g}/{d:g}（{100*n/d:.1f}%） | {c["failed"]+c["pending"]} | '
                     f'{fmt(m["corrections_mean"])} | {fmt(m["messages_mean"])} | {tokens:,} |')
        rows.append({'method':name,'directory':str(folder),'summary':s,
                     'assistant_memory_max_tokens':config.get('default_collaborator_max_tokens')})
    lines+=['','平均提醒和消息数仅以完成会话为分母。总Token包含该组全部API输入输出和重试。',
        '8192为助教回答和会后记忆调用上限；模拟用户及评分器沿用原设置。',
        '模板未改，但现有预算占位符和输入预留空间随8192更新。额度是上限，实际费用看实际Token。',
        '参考组为已有结果，没有重跑；不同批次独立运行，存在随机性。']
    out.mkdir(parents=True,exist_ok=True)
    write_json(out/'comparison_output_budget.json',{'groups':rows,'matched_fields':MATCH})
    (out/'comparison_output_budget.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    print(out/'comparison_output_budget.md')


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('old-dir','new-dir','baseline-dir','no-memory-dir','out'):
        p.add_argument('--'+name,type=Path,required=True)
    a=p.parse_args()
    report(a.old_dir,a.new_dir,a.baseline_dir,a.no_memory_dir,a.out)
