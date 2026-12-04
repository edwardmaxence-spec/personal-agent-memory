"""Verify a checkout locally; deny outbound sockets before importing the project."""
import ast
import contextlib
import hashlib
import io
import os
from pathlib import Path
import runpy
import socket
import sys
import unittest
from unittest.mock import patch

root = Path.cwd()
sys.path.insert(0, str(root))
os.environ.update(LITELLM_LOCAL_MODEL_COST_MAP='True', HF_HUB_OFFLINE='1', DO_NOT_TRACK='1')

def blocked(*args, **kwargs):
    raise AssertionError('Network access prohibited during offline verification')

with patch.object(socket.socket, 'connect', blocked), patch.object(socket.socket, 'connect_ex', blocked):
    for path in [root / n for n in ('run.py', 'run_logiqa_smoke.py')] + list((root/'collaborativeagents').rglob('*.py')) + list((root/'tests').glob('*.py')):
        ast.parse(path.read_bytes(), filename=str(path))
    import run
    import offline_check
    from collaborativeagents.agents import UserAgent, CollaboratorAgent
    from collaborativeagents.conversation_evaluator import ConversationEvaluator
    import json
    # Hash actual prompts and the complete generated/evaluated record for a
    # deterministic equivalence check against the preserved runnable baseline.
    calls = []
    records = []
    def observe(label, fn):
        def capture(self, messages):
            calls.append([label, messages])
            return fn(self, messages)
        return capture
    original = run.run_user_profiles
    def observe_result(**kwargs):
        original(**kwargs)
        records.append(json.loads(Path(kwargs['output_file']).read_text()))
    with patch.object(offline_check, 'collaborator_reply', observe('agent', offline_check.collaborator_reply)), \
         patch.object(offline_check, 'user_reply', observe('user', offline_check.user_reply)), \
         patch.object(run, 'run_user_profiles', observe_result), contextlib.redirect_stdout(io.StringIO()):
        offline_check.main()
    print('Baseline-equivalence digest:', hashlib.sha256(json.dumps([calls, records], sort_keys=True).encode()).hexdigest())
    if (root / 'tests').exists():
        suite = unittest.defaultTestLoader.discover(str(root/'tests'))
        if not unittest.TextTestRunner().run(suite).wasSuccessful():
            raise SystemExit(1)
    if (root/'collaborativeagents/mechanisms.py').exists():
        from collaborativeagents.mechanisms import AVAILABLE
        for script in ('run.py', 'run_logiqa_smoke.py'):
            with patch.object(sys, 'argv', [script, '--help']), contextlib.redirect_stdout(io.StringIO()) as result:
                try:
                    runpy.run_path(str(root/script), run_name='__main__')
                except SystemExit as done:
                    assert done.code == 0
                assert '--mechanism' in result.getvalue() and all(name in result.getvalue() for name in AVAILABLE)
    print('Syntax, command-line wiring, offline checks passed in', root.name)
