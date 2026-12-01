import json
import unittest

from collaborativeagents.twostage import two_stage_response, TASK_VIEW, SOLVE, PRESENT


class FixtureAgent:
    agent_notes = "PRIVATE-NOTES: user likes bullet points"
    num_retries = 1
    with_proper_scaffolding = True

    def __init__(self, *responses):
        self.responses = iter(responses)
        self.requests = []
        self.selected = 0

    def completion(self, messages):
        self.requests.append(messages)
        return json.dumps(next(self.responses))

    def truncate_messages(self, messages):
        return messages

    def add_scaffolding_to_conversation(self, messages):
        self.selected += 1
        messages[0]["content"] = "SELECTED NOTES\n" + messages[0]["content"]
        return messages


class TwoStageTest(unittest.TestCase):
    task = "Which option equals 2 + 3? A: 5. B: 6."
    request = "Use bullet points. " + task

    def answer(self, rewrite):
        agent = FixtureAgent({"ready": True, "spans": [{"turn": 0, "text": self.task}]},
                             {"kind": "answer", "conclusion": "A", "explanation": "2 + 3 gives 5."},
                             rewrite)
        turns = [{"role": "user", "content": self.request}]
        result = two_stage_response(agent, turns)
        self.assertEqual(turns[0]["content"], self.request)
        return agent, result

    def test_solve_only_sees_visible_task_and_presentation_receives_notes(self):
        agent, result = self.answer({"locked": "A", "text": "- Result: [[LOCKED]]."})
        self.assertEqual(result["response"], "- Result: A.")
        self.assertEqual(agent.requests[0][0]["content"], TASK_VIEW)
        self.assertEqual(agent.requests[1][0]["content"], SOLVE)
        self.assertTrue(agent.requests[2][0]["content"].startswith(PRESENT))
        self.assertNotIn("PRIVATE-NOTES", str(agent.requests[:2]))
        self.assertNotIn("Use bullet points", str(agent.requests[1]))
        self.assertIn(self.task, str(agent.requests[1]))
        self.assertEqual(agent.selected, 1)
        self.assertIn("PRIVATE-NOTES", str(agent.requests[2]))
        self.assertIn("SELECTED NOTES", str(agent.requests[2]))

    def test_lock_mismatch_or_explicit_contradiction_uses_original_draft(self):
        for rewrite in [{"locked": "B", "text": "[[LOCKED]]"},
                        {"locked": "A", "text": "The answer is B.\n- [[LOCKED]]"},
                        {"locked": "A", "text": "The answer is not [[LOCKED]]"},
                        {"locked": "A", "text": "Anything but [[LOCKED]]"},
                        {"locked": "A", "text": "The answer is not A.\n[[LOCKED]]"},
                        {"locked": "A", "text": "Missing marker"}]:
            with self.subTest(rewrite=rewrite):
                _, result = self.answer(rewrite)
                self.assertTrue(result["two_stage"]["fallback_to_draft"])
                self.assertEqual(result["response"], "2 + 3 gives 5.\nA")

    def test_incomplete_turn_returns_question_without_solving(self):
        agent = FixtureAgent({"ready": False, "spans": [], "question": "What are the clues?"},
                             {"locked": "What are the clues?", "text": "Happy to help.\n- [[LOCKED]]"})
        result = two_stage_response(agent, [{"role": "user", "content": "Help with this puzzle?"}])
        self.assertIn("What are the clues?", result["response"])
        self.assertEqual(len(agent.requests), 2)
        self.assertEqual(result["two_stage"]["kind"], "clarify")
        self.assertFalse(result["two_stage"]["fallback_to_draft"])

    def test_locked_line_can_lead_or_follow_the_explanation(self):
        for text in ["- [[LOCKED]]\n2 + 3 gives 5.", "2 + 3 gives 5.\n答案：[[LOCKED]]。"]:
            with self.subTest(text=text):
                _, result = self.answer({"locked": "A", "text": text})
                self.assertEqual(result["response"], text.replace("[[LOCKED]]", "A"))
                self.assertFalse(result["two_stage"]["fallback_to_draft"])

    def test_rejects_task_details_not_in_visible_dialogue(self):
        agent = FixtureAgent({"ready": True, "spans": [{"turn": 0, "text": "Secret solution = B"}]})
        result = two_stage_response(agent, [{"role": "user", "content": self.task}])
        self.assertIsNone(result)
        self.assertEqual(len(agent.requests), 1)

    def test_api_receives_one_user_message_and_truncated_turns_cannot_supply_evidence(self):
        class ShortWindow(FixtureAgent):
            def truncate_messages(self, messages):
                if messages[0]["content"] == TASK_VIEW and len(json.loads(messages[1]["content"])) > 1:
                    return messages[:1]
                return messages

        turns = [{"role": "assistant", "content": "dropped historic clue"},
                 {"role": "user", "content": self.task}]
        agent = ShortWindow({"ready": True, "spans": [{"turn": 0, "text": "historic clue"}]})
        self.assertIsNone(two_stage_response(agent, turns))
        self.assertEqual([m["role"] for m in agent.requests[0]], ["system", "user"])
        self.assertEqual([m["turn"] for m in json.loads(agent.requests[0][1]["content"])], [1])
        self.assertNotIn("historic clue", agent.requests[0][1]["content"])


if __name__ == "__main__":
    unittest.main()
