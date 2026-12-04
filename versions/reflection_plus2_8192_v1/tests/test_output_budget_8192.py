"""Offline checks for assistant/memory 8192; no real API calls."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch
import collaborativeagents.agents.collaborator_agent as module


class OutputBudget8192(unittest.TestCase):
    def test_assistant_and_memory_share_8192_default(self):
        agent = module.CollaboratorAgent(model_name='deepseek/deepseek-flash', num_retries=1)
        self.assertEqual(agent.max_new_tokens, 8192)
        self.assertEqual(agent.kwargs['max_tokens'], 8192)
        reply = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content='ok'))])
        with patch.object(module, 'llm_completion', return_value=reply) as endpoint:
            agent.completion([{'role': 'user', 'content': 'synthetic input'}])
        self.assertEqual(endpoint.call_args.kwargs['max_tokens'], 8192)
        self.assertEqual(endpoint.call_args.kwargs['temperature'], 1.0)

    def test_context_reserves_8192_without_changing_context_limit(self):
        agent = module.CollaboratorAgent(model_name='deepseek/deepseek-flash', num_retries=1)
        self.assertEqual(agent.max_context_tokens, 16384)
        messages = [{'role':'system','content':'system'}, {'role':'user','content':'old'},
                    {'role':'user','content':'task'}]
        def count(*, model, messages):
            return 10000 if len(messages) == 3 else 1000
        with patch.object(module, 'token_counter', side_effect=count):
            self.assertEqual(agent.truncate_messages(messages), [messages[0], messages[2]])
        self.assertEqual(len(messages), 3)


if __name__ == '__main__':
    unittest.main()
