"""DS/user executes this offline verification; Codex has NOT run it.

Outbound network is prohibited. Fake API verifies real runner wiring, user isolation,
per-user order, API semaphore, preserved non-thinking and solve budgets, and resume.
"""
import ast
from concurrent.futures import ThreadPoolExecutor
import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))
os.environ.update(LITELLM_LOCAL_MODEL_COST_MAP='True', HF_HUB_OFFLINE='1', DO_NOT_TRACK='1')


def block_network(event, args):
    if event in {'socket.connect', 'socket.getaddrinfo', 'socket.sendto', 'socket.sendmsg'}:
        raise AssertionError('Network prohibited during offline verification')


sys.addaudithook(block_network)
import run_mathhard_parallel as experiment
import run_reflection_plus2_mathhard as plus2
import parallel_runtime
import parallel_summary
from collaborativeagents.twostage import parse_solve, SOLVE_MAX_TOKENS
import verify_smoke

ENV = {'DEEPSEEK_API_BASE': 'https://api.deepseek.com/v1',
       'DEEPSEEK_API_KEY': 'offline-placeholder', 'DEEPSEEK_MODEL': 'deepseek-flash'}
PROFILES = [{'i':i, 'persona':f'synthetic learner {i}',
             'preferences':[verify_smoke.PREFERENCE, 'concise', 'polite']} for i in range(3)]
SAMPLES = [{'problem':verify_smoke.QUESTION, 'solution':'B'},
           {'problem':verify_smoke.NEXT_QUESTION, 'solution':'B'}]


class Fake:
    def __init__(self):
        self.lock = threading.Lock()
        self.requests = []
        self.steps = []
        self.active = self.peak = 0

    def create(self, **kwargs):
        assert kwargs['model'] == 'deepseek-flash'
        assert kwargs['extra_body']['thinking']['type'] == 'disabled'
        with self.lock:
            self.requests.append(kwargs)
            self.active += 1
            self.peak = max(self.peak, self.active)
        try:
            time.sleep(0.002)  # allow overlap; no network
            content = verify_smoke.canned_reply(kwargs['messages'], self.steps)
            usage = SimpleNamespace(model_dump=lambda: {'prompt_tokens':10,'completion_tokens':5,'total_tokens':15})
            return SimpleNamespace(choices=[SimpleNamespace(
                message=SimpleNamespace(content=content),finish_reason='stop')],
                usage=usage,model='deepseek-flash')
        finally:
            with self.lock:
                self.active -= 1

    def client(self, **kwargs):
        return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=self.create)), close=lambda:None)


@contextlib.contextmanager
def fake_environment(fake):
    with patch.object(experiment, 'dotenv_values', return_value=dict(ENV)), \
         patch.object(experiment.run, 'load_dataset', return_value=(SAMPLES,'Work with the agent to solve this math problem:')) as loader, \
         patch.object(experiment.run, 'load_user_profiles', return_value=PROFILES), \
         patch.object(parallel_runtime, 'OpenAI', side_effect=fake.client), \
         patch.object(experiment.legacy.collaborator_module, 'token_counter', return_value=100), \
         contextlib.redirect_stdout(io.StringIO()):
        yield loader


def command(out, name, group='both', extra=()):
    return ['--env-file','unused.env','--output-root',str(out),'--run-name',name,
            '--users','3','--sessions','2','--user-workers','3','--api-concurrency','2',
            '--group',group,'--progress-seconds','0.05',*extra]


class ParallelChecks(unittest.TestCase):
    def test_numeric_math_answer_remains_supported(self):
        self.assertEqual(SOLVE_MAX_TOKENS, 2048)
        draft, error = parse_solve('2+3=5.\n{"kind":"answer","conclusion":"5","explanation":"sum"}')
        self.assertIsNone(error)
        self.assertEqual(draft['conclusion'],'5')

    def test_thread_local_context_and_call_delta(self):
        with tempfile.TemporaryDirectory() as temporary:
            runtime = parallel_runtime.ParallelRuntime(settings=ENV,
                log_path=Path(temporary)/'calls.jsonl',prior_calls=0,max_calls=10,max_hours=1,
                api_concurrency=2,request_timeout=1,simulator_contract='')
            barrier = threading.Barrier(2)
            def worker(index):
                runtime.state['context']={'user':index,'session':index,'phase':'fixture'}
                runtime.local.calls=index+10
                barrier.wait(timeout=3)
                return runtime.state['context']['user'],runtime.state['calls']
            with ThreadPoolExecutor(max_workers=2) as pool:
                a=pool.submit(worker,0);b=pool.submit(worker,1)
                self.assertEqual([a.result(),b.result()],[(0,10),(1,11)])
            self.assertEqual(runtime.total_calls,0)

    def test_real_two_group_runner_isolation_and_summary(self):
        fake=Fake()
        with tempfile.TemporaryDirectory() as temporary, fake_environment(fake) as loader:
            out=Path(temporary)
            self.assertEqual(experiment.main(command(out,'check')),0)
            loader.assert_called_once_with('math-hard',20)
            self.assertLessEqual(fake.peak,2)
            for group in ['baseline','full']:
                folder=out/'check'/group
                config=parallel_runtime.read_json(folder/'config.json')
                self.assertEqual(config['dataset'],'math-hard')
                self.assertEqual(config['session_attempts'],3)
                self.assertEqual(config['internal_solve_max_tokens'],SOLVE_MAX_TOKENS if group=='full' else None)
                rows=[json.loads(line) for line in (folder/'api_calls.jsonl').read_text(encoding='utf-8').splitlines()]
                self.assertEqual(len(set(r['call'] for r in rows)),len(rows))
                saved_calls=0
                for index in range(3):
                    record=parallel_runtime.read_json(folder/'users'/f'user_{index:02d}.json')
                    self.assertEqual(record['profile']['i'],index)
                    self.assertEqual([s['session_index'] for s in record['sessions']],[0,1])
                    self.assertEqual(record['sessions'][0]['notes_before'],'')
                    self.assertTrue(record['sessions'][1]['notes_before'])
                    saved_calls+=sum(e['api_calls'] for e in record['session_records'])
                    sessions=[r['session'] for r in sorted(rows,key=lambda x:x['call']) if r['user']==index]
                    self.assertEqual(sessions,sorted(sessions))
                    for row in rows:
                        if row['user']==index and row['role']=='simulated_user':
                            self.assertIn(f'synthetic learner {index}',row['messages'][0]['content'])
                self.assertEqual(saved_calls,len(rows))
                summary=parallel_runtime.read_json(folder/'summary.json')
                self.assertEqual(summary['counts']['completed'],6)
                self.assertEqual(summary['counts']['pending'],0)
                self.assertEqual(summary['cost']['api_calls_total'],len(rows))
            comparison=parallel_runtime.read_json(out/'check'/'comparison.json')
            self.assertEqual(comparison['problems'],[])

    def test_resume_finished_run_does_not_repeat_requests(self):
        fake=Fake()
        with tempfile.TemporaryDirectory() as temporary, fake_environment(fake):
            out=Path(temporary)
            self.assertEqual(experiment.main(command(out,'resume')),0)
            count=len(fake.requests)
            self.assertEqual(experiment.main(command(out,'resume',extra=['--resume'])),0)
            self.assertEqual(len(fake.requests),count)

    def test_prepare_makes_no_model_calls(self):
        fake=Fake()
        with tempfile.TemporaryDirectory() as temporary, fake_environment(fake):
            self.assertEqual(experiment.main(command(Path(temporary),'prepare',extra=['--prepare-only'])),0)
            self.assertEqual(fake.requests,[])

    def test_reflection_plus2_entry_reuses_baseline_with_1_and_3_off(self):
        fake=Fake()
        with tempfile.TemporaryDirectory() as temporary, fake_environment(fake):
            out=Path(temporary)
            self.assertEqual(experiment.main(command(out,'base',group='baseline')),0)
            baseline=out/'base'/'baseline'
            # Synthetic fixture represents the reused OLD 2048 baseline, not a new experiment.
            reference_config=parallel_runtime.read_json(baseline/'config.json')
            reference_config['default_collaborator_max_tokens']=2048
            parallel_runtime.write_json(baseline/'config.json',reference_config)
            before_requests,before_steps=len(fake.requests),len(fake.steps)
            argv=['--env-file','unused.env','--output-root',str(out),'--run-name','plus',
                  '--users','3','--sessions','2','--user-workers','3','--api-concurrency','2',
                  '--progress-seconds','0.05','--baseline-dir',str(baseline)]
            self.assertEqual(plus2.main(argv),0)
            steps=fake.steps[before_steps:]
            requests=fake.requests[before_requests:]
            for required in ('annotate','boundary_propose','boundary_verify','original_answer'):
                self.assertIn(required,steps)
            for forbidden in ('original_update','contrast','task_view','solve','present'):
                self.assertNotIn(forbidden,steps)
            # Record-only provenance never reaches a model input.
            for request in requests:
                for message in request['messages']:
                    self.assertNotIn('session_index',message['content'])
            rule_line='- [Comparing options] '+verify_smoke.RULE
            folder=out/'plus'/'reflection_plus_2'
            config=parallel_runtime.read_json(folder/'config.json')
            self.assertEqual(config['mechanisms'],['boundary'])
            self.assertEqual(config['mechanisms_fixed_off'],['contrast','twostage'])
            self.assertEqual(config['evidence_source'],'public')
            self.assertIsNone(config['internal_solve_max_tokens'])
            self.assertIn('mechanism 2 only',config['method'])
            self.assertFalse(config['baseline_reference']['rerun'])
            changed={c['path'] for c in config['version_vs_baseline_snapshot']['changed_files']}
            for path in ('collaborativeagents/boundary.py','collaborativeagents/agents/collaborator_agent.py',
                         'experiment_summary.py','run_mathhard_parallel.py'):
                self.assertIn(path,changed)
            self.assertNotIn('collaborativeagents/contrast.py',changed)
            self.assertNotIn('collaborativeagents/twostage.py',changed)
            self.assertIn('run_reflection_plus2_mathhard.py',config['version_vs_baseline_snapshot']['added_files'])
            for index in range(3):
                record=parallel_runtime.read_json(folder/'users'/f'user_{index:02d}.json')
                self.assertEqual([s['session_index'] for s in record['sessions']],[0,1])
                first=record['sessions'][0]
                self.assertNotIn('two_stage',json.dumps(first['full_conversation_log']))
                update=first['agent_notes']
                self.assertNotIn('pair_reviews',update)
                self.assertEqual(update['unused_statements'],0)
                entry,=update['boundary_audit']
                self.assertEqual((entry['status'],entry['change'],entry['parse_failed']),('verified','new_rule',False))
                rule,=json.loads(record['sessions'][1]['notes_before'])['rules']
                example,=rule['examples']
                self.assertEqual(example['source'],{'session_index':0,'evidence_source':'public'})
                self.assertEqual(rule['scope_basis'],[])
            # The second session's answer prompt carries the rendered rule line, not the evidence.
            # Identify answer requests by prompt prefix (steps/requests are not aligned under concurrency).
            answer_prompts=[r['messages'][0]['content'] for r in requests if r['messages'][0]['content'].startswith(
                ('You are an AI agent helping users','You are a collaborative AI agent helping users'))]
            self.assertTrue(any(rule_line in p for p in answer_prompts))
            self.assertFalse(any('negative_excerpt' in p or 'positive_excerpt' in p for p in answer_prompts))
            summary=parallel_runtime.read_json(folder/'summary.json')
            self.assertEqual(summary['counts']['completed'],6)
            alone=summary['mechanism']['boundary_alone']
            self.assertEqual(alone['sessions'],6)
            self.assertEqual(alone['verified'],3)
            self.assertEqual(alone['change_new_rule'],3)
            self.assertEqual(alone['parse_failed_propose']+alone['parse_failed_check'],0)
            comparison=parallel_runtime.read_json(out/'plus'/'comparison_vs_baseline.json')
            self.assertEqual(comparison['problems'],[])
            self.assertTrue(comparison['expected_version_differences'])
            # A baseline that does not match the requested users is refused before any request.
            count=len(fake.requests)
            with self.assertRaises(RuntimeError):
                plus2.main(['--env-file','unused.env','--output-root',str(out),'--run-name','plus_bad',
                            '--users','2','--sessions','2','--baseline-dir',str(baseline)])
            self.assertEqual(len(fake.requests),count)
            self.assertFalse((out/'plus_bad').exists())


if __name__=='__main__':
    for name in ['run_mathhard_parallel.py','run_reflection_plus2_mathhard.py','parallel_runtime.py','parallel_summary.py',
                 'tests/verify_mathhard_parallel.py']:
        ast.parse((ROOT/name).read_text(encoding='utf-8'),filename=name)
    unittest.main()
