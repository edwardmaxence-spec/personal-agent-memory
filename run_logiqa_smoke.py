"""One user, two cached LogiQA sessions; original Reflection memory algorithm."""
import argparse
import json
from collaborativeagents.mechanisms import add_mechanism_argument, add_evidence_argument, selected
import os
import sys
import time
import hashlib
import subprocess
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse
from unittest.mock import patch

os.environ.setdefault('LITELLM_LOCAL_MODEL_COST_MAP', 'True')
from dotenv import load_dotenv
from openai import OpenAI, APIError
import run
import collaborativeagents.agents.collaborator_agent as collaborator_module
import collaborativeagents.agents.user_agent as user_module
import collaborativeagents.conversation_evaluator as evaluator_module
from collaborativeagents.agents import CollaboratorAgent
from collaborativeagents.conversation_generator import ConversationGenerator
from collaborativeagents.conversation_evaluator import ConversationEvaluator
from collaborativeagents.structured import StructuredOutputError

ROOT = Path(__file__).resolve().parent


def write_json(path, obj):
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding='utf-8')
    temporary.replace(path)


def main():
    parser = argparse.ArgumentParser(description="LogiQA two-session smoke runner")
    add_mechanism_argument(parser)
    add_evidence_argument(parser)
    arguments = parser.parse_args()
    mechanisms = selected(arguments.mechanism)
    evidence_source = arguments.evidence_source
    load_dotenv(ROOT / '.env', override=False)
    base = os.getenv('DEEPSEEK_API_BASE', '').rstrip('/')
    model = os.getenv('DEEPSEEK_MODEL', '')
    key = os.getenv('DEEPSEEK_API_KEY', '')
    if urlparse(base).hostname != 'api.deepseek.com' or urlparse(base).scheme != 'https':
        sys.exit('Expected official HTTPS endpoint. No request sent.')
    if not key or model != 'deepseek-flash':
        sys.exit('Expected locally configured key and verified Flash model. No request sent.')
    data, description = run.load_dataset('logiqa', 20)
    samples = data[:2]
    profile = run.load_user_profiles()[0]
    folder = ROOT / 'outputs' / ('logiqa_reflection_smoke_' + datetime.now().strftime('%Y%m%d_%H%M%S'))
    if mechanisms:
        folder = folder.with_name(folder.name + "_" + "_".join(sorted(mechanisms)))
    if evidence_source != 'public':
        folder = folder.with_name(folder.name + '_' + evidence_source)
    folder.mkdir(parents=True, exist_ok=False)
    print('OUTPUT_DIR=' + str(folder), flush=True)
    started = time.monotonic()
    client = OpenAI(api_key=key, base_url=base, timeout=60, max_retries=0)
    usage_records = []
    sessions = []
    git_head = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
    write_json(folder / 'config.json', {
        'dataset': 'logiqa', 'source_cache_size': 20, 'source_seed': 42,
        'sample_indices': [0, 1], 'user_ids': [profile['i']], 'max_turns': 10,
        'method': 'Reflection Memory with ' + ', '.join(sorted(mechanisms)) if mechanisms else 'original Reflection Memory with proper scaffolding',
        'mechanisms': sorted(mechanisms), 'evidence_source': evidence_source,
        'model_all_roles': model, 'api_base': base, 'thinking': 'disabled',
        'git_head': git_head, 'working_tree_has_setup_fixes': True,
        'purpose': 'pipeline smoke test only, not method effectiveness evaluation',
        'safety_limits': {'max_api_calls': 100, 'max_elapsed_seconds': 900, 'request_timeout': 60},
        'transport': 'OpenAI SDK adapter; original prompts, temperature and token limits retained',
        'structured_output': 'JSON object enforced for simulated user and judge; simulator final input repeats output contract; collaborator remains free text',
        'samples_sha256': hashlib.sha256(json.dumps(samples, sort_keys=True).encode()).hexdigest(),
    })

    def adapter(role):
        def complete(*, model=None, messages=None, num_retries=None, **kwargs):
            if len(usage_records) >= 100 or time.monotonic() - started > 900:
                raise RuntimeError('Smoke test limit reached; stop rather than retry.')
            number = len(usage_records) + 1
            if role == 'simulated_user':
                messages = [dict(message) for message in messages]
                messages[-1]['content'] += ('\n\n[Simulator output contract: continue your assigned USER SIMULATOR role. '
                    'Return the complete JSON object specified by your system instructions, with '
                    'preference_1_satisfied, preference_2_satisfied, preference_3_satisfied, enforce_preferences, '
                    'reasoning, draft_answer, should_terminate, and response. '
                    'The natural-language reply to the agent belongs ONLY in the response string. '
                    'Do not output a plain conversation reply outside JSON.]')
            row = {'call': number, 'role': role, 'messages': messages}
            usage_records.append(row)
            print(f'API {number}: {role}', flush=True)
            tick = time.monotonic()
            try:
                response = client.chat.completions.create(
                    model=os.environ['DEEPSEEK_MODEL'], messages=messages,
                    temperature=kwargs.get('temperature', 1.0),
                    max_tokens=kwargs.get('max_tokens', 1024),
                    extra_body={'thinking': {'type': 'disabled'}},
                    **({'response_format': {'type': 'json_object'}} if role in {'simulated_user', 'judge'} else {}),
                )
            except APIError as error:
                row['error'] = type(error).__name__
                raise RuntimeError(f'API {type(error).__name__}; HTTP {getattr(error, "status_code", "unknown")}') from None
            else:
                row.update(reported_model=response.model,
                           response=response.choices[0].message.content,
                           finish_reason=response.choices[0].finish_reason,
                           usage=response.usage.model_dump() if response.usage else {})
                if role == 'simulated_user':
                    try:
                        payload = json.loads(response.choices[0].message.content)
                        assert isinstance(payload, dict) and all(field in payload for field in
                            ('reasoning', 'draft_answer', 'should_terminate', 'response'))
                    except (ValueError, TypeError, AssertionError):
                        raise RuntimeError('Simulator output protocol failed; stopping without repeated identical calls') from None
                return response
            finally:
                row['elapsed_seconds'] = round(time.monotonic() - tick, 3)
                with (folder / 'api_calls.jsonl').open('a', encoding='utf-8') as stream:
                    stream.write(json.dumps(row, ensure_ascii=False) + '\n')
        return complete

    model_for_baseline = 'deepseek/' + model
    generator = ConversationGenerator(user_task_description=description,
        user_persona=profile['persona'],
        user_preferences='\n'.join(f'{i+1}. {p}' for i, p in enumerate(profile['preferences'])),
        max_turns=10, with_proper_scaffolding=True, num_retries=1, batch_size=1,
        user_model_name=model_for_baseline, collaborator_model_name=model_for_baseline)
    summary = {'status': 'running', 'requested_sessions': 2}
    notes = ''
    failures = []

    def checkpoint(evaluation=None):
        record = {'profile': profile, 'sessions': sessions}
        if failures:  # key only present when something failed; baseline records stay byte-identical
            record['failed_sessions'] = failures
        write_json(folder / 'conversations.json', record)
        if evaluation is not None:
            write_json(folder / 'results.json', {**record, 'evaluation': evaluation})
    try:
        with patch.object(collaborator_module, 'llm_completion', adapter('collaborator_and_memory')), \
             patch.object(user_module, 'llm_completion', adapter('simulated_user')), \
             patch.object(evaluator_module, 'completion', adapter('judge')):
            for index, sample in enumerate(samples):
                print(f'SESSION {index+1}/2; previous memory present: {bool(notes)}', flush=True)
                agent = CollaboratorAgent(model_name=model_for_baseline, agent_notes=notes, mechanisms=mechanisms,
                                          evidence_source=evidence_source, with_proper_scaffolding=True, num_retries=1)
                result = generator.generate_conversation_with_reflective_agent(sample, agent)
                if result is None:
                    # Like run.py: a failed session is skipped and the notes stay unchanged.
                    failures.append({'session_index': index, 'phase': 'conversation',
                                     'notes_before': notes, **(agent.last_failure or {'stage': 'unknown'})})
                    checkpoint()
                    print(f'SESSION {index+1} FAILED in conversation; continuing with unchanged notes', flush=True)
                    continue
                result['notes_before'] = notes
                result['session_index'] = index
                try:
                    updated = agent.update_session_notes(notes, result)
                except StructuredOutputError as error:
                    # The conversation itself is complete and still scored; memory is not updated.
                    result['agent_notes'] = {'agent_notes': notes, 'memory_update_failed': error.stage}
                    failures.append({'session_index': index, 'phase': 'memory_update',
                                     'stage': error.stage, 'attempts': error.attempts})
                    sessions.append(result)
                    checkpoint()
                    print(f'SESSION {index+1} memory update FAILED ({error.stage}); notes unchanged', flush=True)
                    continue
                if not updated or not isinstance(updated.get('agent_notes'), str):
                    raise RuntimeError('Memory update failed; preserved conversation in checkpoint')
                notes = updated['agent_notes']
                result['agent_notes'] = updated
                sessions.append(result)
                checkpoint()
                print(f'SESSION {index+1} saved; messages={len(result["conversation"])}', flush=True)
            failed_conversations = sum(f['phase'] == 'conversation' for f in failures)
            summary.update(status='complete_with_failures' if failures else 'complete',
                completed_sessions=len(sessions), failed_sessions=failed_conversations,
                failed_memory_updates=sum(f['phase'] == 'memory_update' for f in failures),
                failure_stages=[f"session {f['session_index']+1}: {f['phase']}/{f['stage']}" for f in failures],
                warnings=['Two sessions cannot estimate method effectiveness or match full benchmark scores.'])
            if sessions:
                evaluator = ConversationEvaluator('logiqa', num_retries=1, model_name=model_for_baseline)
                evaluation = evaluator.evaluate_conversations(sessions)
                checkpoint(evaluation)
                enforcements = [sum(m.get('enforce_preferences') in (True, 'True')
                                for m in s['full_conversation_log']) for s in sessions]
                solved = sum(float(e['evaluation']['accuracy']['accuracy']) for e in evaluation['evaluated_conversations'])
                summary.update(task_success=evaluation['average_accuracy'],
                    task_success_failures_as_wrong=solved / 2,
                    average_user_effort=sum(enforcements)/len(enforcements),
                    average_conversation_length=evaluation['average_conversation_length'],
                    second_session_has_previous_notes=any(s['session_index'] == 1 and bool(s['notes_before'])
                                                          for s in sessions))
            else:
                checkpoint()
    except Exception as error:
        summary.update(status='failed', completed_sessions=len(sessions), error_type=type(error).__name__)
        print('Run stopped; error type: ' + type(error).__name__, flush=True)
        raise
    finally:
        summary.update(elapsed_seconds=round(time.monotonic()-started, 2),
            api_calls=len(usage_records),
            total_tokens=sum((r.get('usage') or {}).get('total_tokens', 0) for r in usage_records))
        write_json(folder / 'summary.json', summary)
        print(json.dumps(summary, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
