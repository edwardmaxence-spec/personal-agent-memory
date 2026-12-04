"""Read five saved MATH-Hard groups and show actual output budgets and metrics; no API."""
import argparse
from pathlib import Path
import parallel_summary
from parallel_runtime import read_json,write_json

EXPECTED=(('No Memory','no_memory',[]),('原版Reflection','baseline',[]),
          ('Reflection＋①','reflection_plus_1',['contrast']),
          ('Reflection＋②','reflection_plus_2',['boundary']),
          ('Reflection＋③（solve8192）','reflection_plus_3',['twostage']))
MATCH=('dataset','samples_sha256','profiles_sha256','session_count','user_indices','user_ids',
       'model_all_roles','api_base','thinking','max_turns','session_attempts','judge_attempts',
       'collaborator_retries','api_transport_retries','max_user_workers','api_concurrency')


def report(dirs,out):
    loaded=[]
    for (name,group,mechanisms),folder in zip(EXPECTED,dirs):
        folder=Path(folder)
        cfg=read_json(folder/'config.json')
        if cfg.get('group')!=group or cfg.get('mechanisms')!=mechanisms:
            raise RuntimeError(f'Wrong method directory: {name}')
        if group=='no_memory' and cfg.get('cross_session_memory') is not False:
            raise RuntimeError('No Memory contains cross-session memory.')
        if group=='reflection_plus_3':
            if cfg.get('internal_solve_max_tokens')!=8192 or cfg.get('default_collaborator_max_tokens')!=2048:
                raise RuntimeError('Expected +3 solve8192, other assistant calls2048.')
        elif cfg.get('default_collaborator_max_tokens')!=8192:
            raise RuntimeError(f'Expected {name} assistant/memory8192.')
        loaded.append((name,folder,cfg))
    for key in MATCH:
        if any(c.get(key)!=loaded[0][2].get(key) for _,_,c in loaded[1:]):
            raise RuntimeError(f'Input mismatch: {key}')
    lines=['# MATH-Hard：5用户×20题，各方法8192版本','',
      '| 方法 | 答对／计划 | 未完成 | 平均提醒次数 | 平均消息数 | 总Token |',
      '| :----: | :-------: | :-----: | :--------: | :-------: | --------: |']
    rows=[]
    for name,folder,cfg in loaded:
        s=parallel_summary.summarize(folder)
        c,m=s['counts'],s['metrics']
        if c['pending']:
            raise RuntimeError('Pending sessions; not a completed comparison.')
        n,d=m['success_rate_planned']['numerator'],m['success_rate_planned']['denominator']
        def metric(x):
            a,b=x['numerator'],x['denominator']
            return '--' if not b else f'{a/b:.3f} ({a:g}/{b:g})'
        tokens=s['cost']['tokens'].get('total_tokens',0)
        lines.append(f'| {name} | {n:g}/{d:g}（{100*n/d:.1f}%） | {c["failed"]+c["pending"]} | '
                     f'{metric(m["corrections_mean"])} | {metric(m["messages_mean"])} | {tokens:,} |')
        rows.append({'method':name,'directory':str(folder),'summary':s,
                     'assistant_memory_max_tokens':cfg.get('default_collaborator_max_tokens'),
                     'solve_max_tokens':cfg.get('internal_solve_max_tokens')})
    lines+=['','前四组：助教回答及记忆相关调用上限8192；第五组③：仅内部solve8192，其他助教调用仍2048。',
       '模拟用户及评分器沿用原设置，实际max_tokens为1024。相同题目/用户不代表相同交互轨迹。',
       '每个方法独立从空记忆开始；同组同一用户跨题积累笔记，No Memory除外。',
       '提醒、消息均值仅以完成会话为分母；总Token包括全部API输入输出和重试。',
       '各组独立运行，输入相同但存在随机性；不能仅凭一个总分认定机制优劣。']
    out=Path(out)
    out.mkdir(parents=True,exist_ok=True)
    write_json(out/'comparison_8192_methods.json',{'groups':rows,'matched_fields':MATCH})
    (out/'comparison_8192_methods.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    print(out/'comparison_8192_methods.md')


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('no-memory-dir','baseline-dir','plus1-dir','plus2-dir','plus3-dir','out'):
        p.add_argument('--'+name,type=Path,required=True)
    a=p.parse_args()
    report([a.no_memory_dir,a.baseline_dir,a.plus1_dir,a.plus2_dir,a.plus3_dir],a.out)
