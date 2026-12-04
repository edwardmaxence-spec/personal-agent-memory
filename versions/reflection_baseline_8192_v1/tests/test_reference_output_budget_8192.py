"""Offline output-budget checks; all transport is mocked."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch
import collaborativeagents.agents.collaborator_agent as module


class ReferenceBudget8192(unittest.TestCase):
    def test_default_and_reflection_calls_use_8192(self):
        for notes, scaffolding in ((None,False), ('synthetic old notes',True)):
            agent=module.CollaboratorAgent(model_name='deepseek/deepseek-flash',agent_notes=notes,
                                          with_proper_scaffolding=scaffolding,num_retries=1)
            self.assertEqual(agent.max_new_tokens,8192)
            self.assertEqual(agent.kwargs['max_tokens'],8192)
            self.assertFalse(agent.mechanisms)
            response=SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content='ok'))])
            with patch.object(module,'llm_completion',return_value=response) as endpoint:
                agent.completion([{'role':'user','content':'synthetic input'}])
            self.assertEqual(endpoint.call_args.kwargs['max_tokens'],8192)
            self.assertEqual(endpoint.call_args.kwargs['temperature'],1.0)

    def test_existing_context_reservation_uses_new_budget(self):
        agent=module.CollaboratorAgent(model_name='deepseek/deepseek-flash',num_retries=1)
        self.assertEqual(agent.max_context_tokens,16384)
        messages=[{'role':'system','content':'system'},{'role':'user','content':'old'},
                  {'role':'user','content':'task'}]
        def count(*,model,messages):
            return 10000 if len(messages)==3 else 1000
        with patch.object(module,'token_counter',side_effect=count):
            self.assertEqual(agent.truncate_messages(messages),[messages[0],messages[2]])
        self.assertEqual(len(messages),3)


if __name__=='__main__':
    unittest.main()
