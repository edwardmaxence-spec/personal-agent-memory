"""Read existing results and write a NEW three-group comparison; no model calls."""
import argparse
import json
from pathlib import Path
import parallel_summary
from parallel_runtime import read_json, write_json


def compare_three(reference_root, no_memory_dir, out):
    reference_root, no_memory_dir, out = map(Path, (reference_root, no_memory_dir, out))
    folders = [('No Memory', no_memory_dir), ('Reflection Memory', reference_root / 'baseline'),
               ('Full (1+2+3)', reference_root / 'full')]
    configs = [read_json(folder / 'config.json') for _, folder in folders]
    common = ('dataset', 'samples_sha256', 'profiles_sha256', 'session_count', 'user_indices',
              'model_all_roles', 'api_base', 'thinking', 'max_turns', 'session_attempts',
              'judge_attempts', 'collaborator_retries', 'api_transport_retries',
              'default_collaborator_max_tokens', 'max_user_workers', 'api_concurrency')
    for key in common:
        if any(c.get(key) != configs[0].get(key) for c in configs[1:]):
            raise RuntimeError(f'Three-group config mismatch: {key}')
    if configs[0].get('group') != 'no_memory' or configs[0].get('cross_session_memory') is not False:
        raise RuntimeError('No Memory configuration missing or wrong.')
    rows = []
    lines = ['# MATH-Hard: 5 users x 20 questions per group', '',
        '| Dataset | Method | Completed / failed / pending | Correct / planned | Correct / judged | Corrections / completed | Messages / completed |',
        '|---|---|---|---|---|---|---|']
    def rate(metric, percent=False):
        n, d = metric['numerator'], metric['denominator']
        value = '--' if not d else (f'{100*n/d:.2f}%' if percent else f'{n/d:.4f}')
        return f'{value} ({n:g}/{d:g})'
    for label, folder in folders:
        summary = parallel_summary.summarize(folder)
        c, m = summary['counts'], summary['metrics']
        rows.append({'method': label, 'folder': str(folder), 'summary': summary})
        lines.append(f'| MATH-Hard | {label} | {c["completed"]} / {c["failed"]} / {c["pending"]} | '
            f'{rate(m["success_rate_planned"], True)} | {rate(m["success_rate_judged"], True)} | '
            f'{rate(m["corrections_mean"])} | {rate(m["messages_mean"])} |')
    lines += ['', 'All groups use the same saved five users and twenty ordered questions (100 sessions per group).',
        'Planned success includes failed/pending/unjudged sessions as unsuccessful.',
        'Corrections and messages cover completed sessions ONLY; different completion sets can bias comparisons.',
        'No Memory retains within-session dialogue but has no cross-session notes, reflection update, or scaffolding.',
        'The new entry reuses the saved shared turn loop; it is not the unchanged official command-line runner.',
        'Baseline and full were measured earlier; No Memory is measured later, not a simultaneous three-arm run.',
        'Code hashes differ because an independent entry and reporter were added; original source is guarded by SOURCE_MANIFEST.',
        'No Memory memory-update statistics are not applicable (zero failures does not mean an update occurred).',
        'Only the new output directory receives this report; reference files are read-only.', '']
    out.mkdir(parents=True, exist_ok=True)
    write_json(out / 'comparison_three.json', {'groups': rows, 'matched_config_fields': common})
    (out / 'comparison_three.md').write_text('\n'.join(lines), encoding='utf-8')
    print(f'THREE_GROUP_COMPARISON={out / "comparison_three.md"}', flush=True)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--reference-root', type=Path, required=True)
    p.add_argument('--no-memory-dir', type=Path, required=True)
    p.add_argument('--out', type=Path, required=True)
    a = p.parse_args()
    compare_three(a.reference_root, a.no_memory_dir, a.out)
