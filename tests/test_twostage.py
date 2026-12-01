import json
import unittest

from collaborativeagents.twostage import (two_stage_response, conflict, check_rewrite,
                                          TASK_VIEW, SOLVE, PRESENT, MAX_PRESENT_CALLS)

FENCE = "\x60\x60\x60"


class FixtureAgent:
    agent_notes = "PRIVATE-NOTES: user likes bullet points"
    num_retries = 1
    with_proper_scaffolding = True

    def __init__(self, *responses):
        self.responses = iter(responses)
        self.requests = []
        self.selected = 0
        self.baseline_calls = 0

    def completion(self, messages):
        self.requests.append(messages)
        item = next(self.responses)
        return item if isinstance(item, str) else json.dumps(item)

    def truncate_messages(self, messages):
        return messages

    def add_scaffolding_to_conversation(self, messages):
        self.selected += 1
        messages[0]["content"] = "SELECTED NOTES\n" + messages[0]["content"]
        return messages

    def baseline_response(self, conversation):
        self.baseline_calls += 1
        return {"response": "BASELINE REPLY"}


TASK = "Which option equals 2 + 3? (A) 5. (B) 6."
REQUEST = "Use bullet points. " + TASK
SOLVED_A = {"reasoning": "2 + 3 = 5, so (A); (B) is 6, wrong.", "kind": "answer",
            "conclusion": "A", "explanation": "2 + 3 gives 5."}
SOLVED_B = dict(SOLVED_A, conclusion="B", reasoning="recheck", explanation="recheck says B")


def view():
    return {"ready": True, "spans": [{"turn": 0, "text": TASK}]}


def run(*rest, draft=SOLVED_A):
    agent = FixtureAgent(view(), draft, *rest)
    turns = [{"role": "user", "content": REQUEST}]
    result = two_stage_response(agent, turns)
    assert turns[0]["content"] == REQUEST
    return agent, result


class TwoStageTest(unittest.TestCase):
    def test_solve_is_isolated_and_presentation_gets_notes(self):
        agent, result = run("- Happy to help!\n- Result: [[LOCKED]].")
        self.assertEqual(result["response"], "- Happy to help!\n- Result: A.")
        self.assertEqual(agent.requests[0][0]["content"], TASK_VIEW)
        self.assertEqual(agent.requests[1][0]["content"], SOLVE)
        self.assertTrue(agent.requests[2][0]["content"].startswith(PRESENT))
        self.assertNotIn("PRIVATE-NOTES", str(agent.requests[:2]))
        self.assertNotIn("Use bullet points", str(agent.requests[1]))
        self.assertIn("PRIVATE-NOTES", str(agent.requests[2]))
        self.assertIn("SELECTED NOTES", str(agent.requests[2]))
        log = result["two_stage"]
        self.assertIsNone(log["fallback"])
        self.assertEqual(log["solve_reasoning"], SOLVED_A["reasoning"])
        self.assertEqual([a["status"] for a in log["presentation_attempts"]], ["ok"])

    def test_solve_reasoning_may_contain_raw_newlines(self):
        raw = '{"reasoning":"line one' + chr(10) + 'line two","kind":"answer","conclusion":"A","explanation":"x"}'
        _, result = run("- [[LOCKED]]", draft=raw)
        self.assertEqual(result["response"], "- A")
        self.assertEqual(result["two_stage"]["solve_reasoning"], "line one" + chr(10) + "line two")

    def test_solve_requires_reasoning_field(self):
        _, result = run(draft={"kind": "answer", "conclusion": "A", "explanation": "x"})
        self.assertIsNone(result)

    def test_plain_text_fences_and_legacy_json_are_accepted(self):
        for raw in [FENCE + "\n- [[LOCKED]]\n" + FENCE, {"locked": "A", "text": "- [[LOCKED]]"},
                    "- **Answer: [[LOCKED]]**"]:
            with self.subTest(raw=raw):
                _, result = run(raw)
                self.assertIsNone(result["two_stage"]["fallback"])
                self.assertIn("A", result["response"])
                self.assertNotIn("[[LOCKED]]", result["response"])

    def test_format_failure_retries_with_feedback(self):
        agent, result = run("- [[LOCKED]] is the answer because 2+3=5", "- [[LOCKED]]\n- 2 + 3 = 5")
        self.assertEqual(result["response"], "- A\n- 2 + 3 = 5")
        retry = agent.requests[3]
        self.assertEqual(retry[-2]["role"], "assistant")
        self.assertIn("Format check failed", retry[-1]["content"])
        self.assertEqual([a["status"] for a in result["two_stage"]["presentation_attempts"]],
                         ["format", "ok"])

    def test_repeated_format_failure_sends_locked_draft(self):
        agent, result = run(*["no marker"] * MAX_PRESENT_CALLS)
        self.assertEqual(result["response"], "2 + 3 gives 5.\nA")
        self.assertEqual(result["two_stage"]["fallback"], "draft")
        self.assertEqual(result["two_stage"]["locked_answer"], "A")
        self.assertEqual(agent.baseline_calls, 0)
        self.assertEqual(len(result["two_stage"]["presentation_attempts"]), MAX_PRESENT_CALLS)

    def test_conflicting_rewrite_is_rewritten_never_resolved(self):
        disputed = "- Checking again, (A) does not satisfy the sum.\n- [[LOCKED]]"
        agent, result = run(disputed, "- [[LOCKED]]")
        self.assertEqual(result["response"], "- A")
        self.assertEqual(len(agent.requests), 4)  # view, solve, two presentations; no second solve
        self.assertTrue(agent.requests[3][0]["content"].startswith(PRESENT))
        self.assertIn("Consistency check failed", agent.requests[3][-1]["content"])
        self.assertEqual(result["two_stage"]["locked_answer"], "A")
        self.assertEqual([a["status"] for a in result["two_stage"]["presentation_attempts"]], ["conflict", "ok"])

    def test_dispute_line_is_logged_and_never_sent(self):
        agent, result = run("[[DISPUTE]] Option A violates the sum.\n- [[LOCKED]]")
        self.assertEqual(result["response"], "- A")
        self.assertNotIn("DISPUTE", result["response"])
        self.assertEqual(result["two_stage"]["presenter_disputes"],
                         [{"attempt": 0, "reason": "Option A violates the sum."}])
        self.assertEqual(len(agent.requests), 3)

    def test_persistent_conflict_keeps_lock_in_fallback(self):
        disputed = "- (B) is the correct answer.\n- [[LOCKED]]"
        agent, result = run(*[disputed] * MAX_PRESENT_CALLS)
        self.assertEqual(result["two_stage"]["fallback"], "draft")
        self.assertEqual(result["response"], "2 + 3 gives 5.\nA")
        self.assertEqual(len(agent.requests), 2 + MAX_PRESENT_CALLS)
        self.assertFalse(result["two_stage"]["fallback_conflicts_lock"])

    def test_incomplete_turn_asks_without_solving(self):
        agent = FixtureAgent({"ready": False, "spans": [], "question": "What are the clues?"},
                             "Happy to help.\n- Question: [[LOCKED]]")
        result = two_stage_response(agent, [{"role": "user", "content": "Help with this puzzle?"}])
        self.assertEqual(result["response"], "Happy to help.\n- Question: What are the clues?")
        self.assertEqual(len(agent.requests), 2)
        self.assertEqual(result["two_stage"]["kind"], "clarify")

    def test_rejects_task_details_not_in_visible_dialogue(self):
        agent = FixtureAgent({"ready": True, "spans": [{"turn": 0, "text": "Secret solution = B"}]})
        self.assertIsNone(two_stage_response(agent, [{"role": "user", "content": TASK}]))
        self.assertEqual(len(agent.requests), 1)

    def test_truncated_turns_cannot_supply_evidence(self):
        class ShortWindow(FixtureAgent):
            def truncate_messages(self, messages):
                if messages[0]["content"] == TASK_VIEW and len(json.loads(messages[1]["content"])) > 1:
                    return messages[:1]
                return messages

        turns = [{"role": "assistant", "content": "dropped historic clue"},
                 {"role": "user", "content": TASK}]
        agent = ShortWindow({"ready": True, "spans": [{"turn": 0, "text": "historic clue"}]})
        self.assertIsNone(two_stage_response(agent, turns))
        self.assertEqual([m["turn"] for m in json.loads(agent.requests[0][1]["content"])], [1])


class ConflictTest(unittest.TestCase):
    def test_detects_disputes(self):
        for text in ["The answer is B.", "So option (A) does **not** satisfy rule 4.",
                     "(B) F, M, T is the consistent option.", "答案是B",
                     "Option A fails the adjacency rule."]:
            with self.subTest(text=text):
                self.assertIsNotNone(conflict(text, "A"))

    def test_ignores_articles_lowercase_and_other_eliminations(self):
        for text in ["A person cannot know this.", "The answer is a bit subtle: (A).",
                     "(B) fails rule 2, so the answer is A.", "- Answer: (A)"]:
            with self.subTest(text=text):
                self.assertIsNone(conflict(text, "A"))

    def test_non_letter_locks_are_not_checked(self):
        self.assertIsNone(conflict("The answer is B.", "What are the choices?"))
        self.assertEqual(check_rewrite("- [[LOCKED]]", "What are the choices?"), ("ok", ""))


if __name__ == "__main__":
    unittest.main()
