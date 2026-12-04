"""Metrics for one group directory of run_logiqa_experiment.py, every value with its denominator.

Definitions (a "session" is one user x one question):
  planned          users x sessions per user
  completed        the conversation finished (within 3 session attempts); used for the memory update
  failed           all 3 session attempts raised an exception; not scored, notes unchanged
  pending          not yet run (stopped or interrupted run)
  judged           completed and the judge returned a score

  success_rate_judged    correct / judged           (official MultiSessionCollab average)
  success_rate_planned   correct / planned          (failed, unjudged, pending count as wrong)
  corrections_mean       sum of user turns with enforce_preferences=True / completed
                         (official run.py: mean over generated conversations)
  messages_mean          sum of len(conversation) / completed; includes the fixed greeting
                         (official averages over judged sessions; equal when no judge failure)
  memory_update_failure_rate  failed memory updates / completed
"""
import json
from collections import Counter
from pathlib import Path

BUCKETS = ((0, 5, '1-5'), (5, 10, '6-10'), (10, 15, '11-15'), (15, 20, '16-20'))


def _enforced(result):
    return sum(m.get('enforce_preferences') in (True, 'True') for m in result['full_conversation_log'])


def _rate(numerator, denominator, definition):
    return {'value': None if not denominator else round(numerator / denominator, 4),
            'numerator': numerator, 'denominator': denominator, 'definition': definition}


def _load(folder):
    config = json.loads((folder / 'config.json').read_text(encoding='utf-8'))
    users = [json.loads(p.read_text(encoding='utf-8')) for p in sorted((folder / 'users').glob('user_*.json'))]
    calls = []
    log = folder / 'api_calls.jsonl'
    if log.exists():
        with open(log, encoding='utf-8') as stream:
            calls = [json.loads(line) for line in stream if line.strip()]
    return config, users, calls


BOUNDARY_ALONE_KEYS = (
    'sessions', 'sessions_notes_changed', 'unused_statements', 'pairs_proposed_on',
    'proposals_checked', 'verified', 'failed_boundary_check', 'invalid_proposal_structure_or_excerpt',
    'no_candidate', 'invalid_proposals', 'parse_failed_propose', 'parse_failed_check',
    'change_new_rule', 'change_revised_rule', 'change_evidence_attached',
    'historical_positives_checked_total', 'historical_negatives_checked_total')


def _boundary_alone(counts, result, notes):
    """Reflection+2 (② alone) counts, over completed sessions with a successful memory update."""
    counts['sessions'] += 1
    counts['sessions_notes_changed'] += notes.get('agent_notes') != result.get('notes_before')
    counts['unused_statements'] += notes.get('unused_statements') or 0
    audit = notes.get('boundary_audit') or []
    counts['pairs_proposed_on'] += len({item.get('pair') for item in audit})
    for item in audit:
        status = item.get('status')
        if status in ('verified', 'failed_boundary_check'):
            counts['proposals_checked'] += 1
            counts['historical_positives_checked_total'] += item.get('historical_positives_checked') or 0
            counts['historical_negatives_checked_total'] += item.get('historical_negatives_checked') or 0
        if status == 'invalid_target_scope_basis_or_excerpt':
            counts['invalid_proposal_structure_or_excerpt'] += 1
        elif status in BOUNDARY_ALONE_KEYS:
            counts[status] += 1
        if item.get('parse_failed') is True:
            counts['parse_failed_' + item.get('parse_stage', 'unknown')] += 1
        if status == 'verified' and item.get('change'):
            counts['change_' + item['change']] += 1


def _mechanism(users):
    replies = Counter()
    memory = Counter()
    audit = Counter()
    boundary_alone = Counter({key: 0 for key in BOUNDARY_ALONE_KEYS})
    for user in users:
        for result in user['sessions']:
            for entry in result['full_conversation_log']:
                ts = entry.get('two_stage')
                if not ts:
                    continue
                replies['replies'] += 1
                replies['clarify_replies'] += ts.get('kind') == 'clarify'
                replies['task_view_retried'] += len(ts.get('task_view_attempts', [])) > 1
                replies['solve_retried'] += len(ts.get('solve_attempts', [])) > 1
                statuses = [a['status'] for a in ts.get('presentation_attempts', [])]
                replies['presentation_retried'] += len(statuses) > 1
                replies['presentation_conflict_attempts'] += statuses.count('conflict')
                replies['presentation_format_attempts'] += statuses.count('format')
                replies['fallback_draft'] += ts.get('fallback') == 'draft'
                replies['presenter_disputes'] += bool(ts.get('presenter_disputes'))
            notes = result.get('agent_notes') or {}
            evidence = notes.get('evidence') or {}
            if evidence:
                memory['sessions_with_evidence_record'] += 1
                memory['correction_pairs'] += len(evidence.get('pairs', []))
                memory['preference_statements'] += len(evidence.get('statements', []))
                memory['annotation_retried'] += len(evidence.get('annotation_attempts', [])) > 1
            for review in (notes.get('pair_reviews') or []) + (notes.get('statement_reviews') or []):
                memory['contrast_inference_retried'] += len(review.get('inference_attempts', [])) > 1
                memory['contrast_cross_task_findings'] += len(review.get('findings', []))
                memory['contrast_rejected_findings'] += len(review.get('rejected_findings', []))
            for item in notes.get('boundary_audit') or []:
                audit[item.get('status')] += 1
            if 'unused_statements' in notes:
                # Only the ②-alone branch writes unused_statements (Reflection+2 record-only counts).
                _boundary_alone(boundary_alone, result, notes)
        try:
            rules = json.loads(user['notes']).get('rules', [])
        except (ValueError, AttributeError):
            rules = []
        memory['stored_rules_at_end'] += len(rules)
    failed_stages = Counter()
    for user in users:
        for entry in user['session_records']:
            for attempt in entry.get('attempts', []):
                stage = (attempt.get('mechanism_failure') or {}).get('stage')
                if attempt['status'] == 'error':
                    failed_stages[stage or attempt.get('error_type')] += 1
    result = {'reply_steps': dict(replies), 'memory_update': dict(memory), 'boundary_audit_status': dict(audit),
              'failed_attempt_causes': dict(failed_stages),
              'denominators': 'reply_steps counts are over assistant replies of completed sessions; '
                              'memory_update counts are over completed sessions'}
    if boundary_alone['sessions']:
        # Present only for ②-alone runs (Reflection+2); other groups' summaries are unchanged.
        result['boundary_alone'] = dict(boundary_alone)
        result['boundary_alone_note'] = (
            'Over completed sessions whose memory update succeeded. parse_failed_* is record only: the '
            'reply was not a JSON object and was handled as before (no candidate / failed check). '
            'Notes length is the JSON rule store incl. examples, not comparable to baseline text notes.')
    return result


def summarize(folder):
    folder = Path(folder)
    config, users, calls = _load(folder)
    per_user_planned = config['session_count']
    planned = per_user_planned * len(config['user_indices'])
    records = [e for u in users for e in u['session_records']]
    completed = [r for u in users for r in u['sessions']]
    judged = [r for r in completed if 'evaluation' in r]
    correct = sum(float(r['evaluation']['accuracy']['accuracy']) for r in judged)
    failed = sum(e['status'] == 'failed' for e in records)
    enforced = sum(_enforced(r) for r in completed)
    messages = sum(len(r['conversation']) for r in completed)
    attempts = [e.get('attempts', []) for e in records]

    by_position = {}
    for low, high, label in BUCKETS:
        if low >= per_user_planned:
            continue
        chosen = [r for r in completed if low <= r['session_index'] < high]
        by_position[label] = _rate(sum(_enforced(r) for r in chosen), len(chosen),
                                   f'corrections in sessions {label} / completed sessions {label}')

    usage = Counter()
    by_role = {}
    for row in calls:
        role = by_role.setdefault(row['role'], Counter())
        role['calls'] += 1
        role['errors'] += 'error' in row
        for key in ('prompt_tokens', 'completion_tokens', 'total_tokens'):
            value = (row.get('usage') or {}).get(key) or 0
            usage[key] += value
            role[key] += value
    # Calls made by the saved run of each session (an interrupted run of a session is rerun on resume;
    # its earlier calls stay in the log and are counted as rerun_or_unsaved).
    calls_saved = sum(e.get('api_calls', 0) for e in records)
    session_seconds = sum(e.get('elapsed_seconds', 0) for e in records)

    per_user = []
    for user in users:
        done = user['sessions']
        scored = [r for r in done if 'evaluation' in r]
        per_user.append({
            'user_index': user['user_index'], 'user_id': user['profile'].get('i'),
            'completed': len(done), 'failed': sum(e['status'] == 'failed' for e in user['session_records']),
            'correct': sum(float(r['evaluation']['accuracy']['accuracy']) for r in scored), 'judged': len(scored),
            'corrections': sum(_enforced(r) for r in done), 'messages': sum(len(r['conversation']) for r in done)})

    summary = {
        'group': config['group'], 'method': config['method'], 'git_head': config['git_head'],
        'users': len(config['user_indices']), 'sessions_per_user': per_user_planned,
        'counts': {
            'planned': planned, 'completed': len(completed), 'failed': failed,
            'pending': planned - len(records), 'judged': len(judged),
            'judge_failed': sum(e.get('judge') == 'failed' for e in records),
            'memory_update_failed': sum(e.get('memory_update') == 'failed' for e in records),
            'sessions_needing_retry': sum(len(a) > 1 for a in attempts),
            'completed_after_retry': sum(len(a) > 1 and e['status'] == 'completed' for a, e in zip(attempts, records)),
            'failed_session_attempts': sum(x['status'] == 'error' for a in attempts for x in a),
        },
        'metrics': {
            'success_rate_judged': _rate(correct, len(judged), 'correct / judged sessions (official)'),
            'success_rate_planned': _rate(correct, planned, 'correct / planned sessions (failures count as wrong)'),
            'corrections_mean': _rate(enforced, len(completed), 'enforce_preferences=True user turns / completed sessions'),
            'messages_mean': _rate(messages, len(completed), 'messages incl. fixed greeting / completed sessions'),
            'memory_update_failure_rate': _rate(sum(e.get('memory_update') == 'failed' for e in records),
                                                len(completed), 'failed memory updates / completed sessions'),
            'corrections_by_position': by_position,
        },
        'cost': {
            'api_calls_total': len(calls), 'api_calls_in_saved_sessions': calls_saved,
            'api_calls_rerun_or_unsaved': len(calls) - calls_saved,
            'api_calls_per_planned_session': round(len(calls) / planned, 2) if planned else None,
            'api_errors': sum('error' in row for row in calls),
            'tokens': dict(usage), 'by_role': {k: dict(v) for k, v in by_role.items()},
            'session_seconds_total': round(session_seconds, 1),
            'seconds_per_saved_session': round(session_seconds / len(records), 1) if records else None,
            'invocation_seconds_total': round(sum(i.get('elapsed_seconds', 0) for i in config.get('invocations', [])), 1),
            'invocations': len(config.get('invocations', [])),
        },
        'per_user': per_user,
    }
    if config['mechanisms']:
        summary['mechanism'] = _mechanism(users)
    return summary


def headline(summary):
    c, m = summary['counts'], summary['metrics']
    return {'group': summary['group'], 'planned': c['planned'], 'completed': c['completed'], 'failed': c['failed'],
            'pending': c['pending'], 'success_judged': m['success_rate_judged']['value'],
            'success_planned': m['success_rate_planned']['value'], 'corrections_mean': m['corrections_mean']['value'],
            'messages_mean': m['messages_mean']['value'], 'api_calls': summary['cost']['api_calls_total'],
            'run_status': summary.get('run_status')}


def scores(folder):
    """(user_index, session_index) -> accuracy, for paired comparison."""
    _, users, _ = _load(Path(folder))
    return {(u['user_index'], r['session_index']): float(r['evaluation']['accuracy']['accuracy'])
            for u in users for r in u['sessions'] if 'evaluation' in r}
