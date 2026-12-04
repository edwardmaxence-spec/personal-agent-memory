"""Offline plumbing check. Synthetic responses; NEVER research results."""
import json
import socket
import tempfile
from pathlib import Path
from unittest.mock import patch

import run
from collaborativeagents.agents import CollaboratorAgent, UserAgent
from collaborativeagents.conversation_evaluator import ConversationEvaluator
from collaborativeagents.prompts import update_agent_notes_prompt, proper_scaffolding_prompt


def collaborator_reply(self, messages):
    text = messages[-1]['content']
    if text.startswith(update_agent_notes_prompt.split('{')[0]):
        return 'For logical reasoning questions, explain the key inference first.'
    if text.startswith(proper_scaffolding_prompt.split('{')[0]):
        return json.dumps({'reasoning': 'synthetic selection', 'relevant_notes': self.agent_notes or ''})
    return 'Synthetic plumbing answer: A.'


def user_reply(self, messages):
    finished = len(messages) > 2
    return json.dumps({'reasoning': 'synthetic user', 'draft_answer': 'A' if finished else '',
                       'should_terminate': finished, 'enforce_preferences': False,
                       'response': 'TERMINATE' if finished else 'Please solve this reasoning question.'})


def main():
    data, _ = run.load_dataset('logiqa', 20)
    profiles = run.load_user_profiles()
    assert len(data) == 20 and len(profiles) >= 1
    selected = data[:2]
    with tempfile.TemporaryDirectory() as temp, \
         patch.object(socket.socket, 'connect', side_effect=AssertionError('Network prohibited in offline check')), \
         patch.object(run, 'load_dataset', return_value=(selected, 'Solve the reasoning question')), \
         patch.object(CollaboratorAgent, 'completion', collaborator_reply), \
         patch.object(UserAgent, 'completion', user_reply), \
         patch('collaborativeagents.agents.collaborator_agent.token_counter', return_value=100), \
         patch.object(ConversationEvaluator, 'completion', return_value='{"reasoning":"synthetic judge","accuracy":1}'):
        output = Path(temp) / 'synthetic.jsonl'
        run.run_user_profiles(dataset_name='logiqa', user_profiles=profiles[:1],
            agent_with_reflection=True, with_proper_scaffolding=True,
            eval_size=2, max_turns=3, batch_size=1,
            user_model_name='offline-placeholder', collaborator_model_name='offline-placeholder',
            judge_model_name='offline-placeholder', output_file=str(output))
        record = json.loads(output.read_text())
        sessions = record['generated_conversations']
        assert len(sessions) == 2
        assert all(s['agent_notes']['agent_notes'] for s in sessions)
        assert record['evaluation']['average_accuracy'] == 1
        assert all(s['full_conversation_log'][-1]['response'] == 'TERMINATE' for s in sessions)
    print('PASS: cached data, simulated conversation, memory update, judge dispatch, metrics, JSONL output.')
    print('OFFLINE SYNTHETIC CHECK ONLY. No API called; no experiment score produced.')


if __name__ == '__main__':
    main()
