"""Offline transport and context-window regression checks for the solve-only override."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import collaborativeagents.agents.collaborator_agent as module
from collaborativeagents.twostage import SOLVE_MAX_TOKENS


class SolveBudgetTest(unittest.TestCase):
    def agent(self):
        agent = module.CollaboratorAgent.__new__(module.CollaboratorAgent)
        agent.model_name = 'deepseek/deepseek-flash'
        agent.num_retries = 1
        agent.max_context_tokens = 16384
        agent.max_new_tokens = 2048
        agent.kwargs = {'temperature': 1.0, 'max_tokens': 2048, 'timeout': 36000000}
        return agent

    def test_transport_override_is_local_and_defaults_are_unchanged(self):
        agent = self.agent()
        reply = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content='ok'))])
        with patch.object(module, 'llm_completion', return_value=reply) as endpoint:
            messages = [{'role': 'user', 'content': 'synthetic input'}]
            self.assertEqual(agent.completion(messages, max_tokens=SOLVE_MAX_TOKENS), 'ok')
            agent.completion(messages)
        requests = endpoint.call_args_list
        self.assertEqual(SOLVE_MAX_TOKENS, 8192)
        self.assertEqual([x.kwargs['max_tokens'] for x in requests], [8192, 2048])
        self.assertEqual(agent.kwargs['max_tokens'], 2048)
        self.assertEqual(agent.max_new_tokens, 2048)
        for request in requests:
            self.assertEqual(request.kwargs['temperature'], 1.0)
            self.assertEqual(request.kwargs['model'], agent.model_name)

    def test_context_reserves_actual_solve_budget(self):
        agent = self.agent()
        messages = [{'role': 'system', 'content': 'solve'},
                    {'role': 'user', 'content': 'old'}, {'role': 'user', 'content': 'task'}]
        def count(*, model, messages):
            return 10000 if len(messages) == 3 else 1000
        with patch.object(module, 'token_counter', side_effect=count):
            self.assertEqual(agent.truncate_messages(messages), messages)
            self.assertEqual(agent.truncate_messages(messages, max_new_tokens=SOLVE_MAX_TOKENS),
                             [messages[0], messages[2]])
        self.assertEqual(len(messages), 3)


if __name__ == '__main__':
    unittest.main()
