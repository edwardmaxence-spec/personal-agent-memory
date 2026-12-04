import json
import unittest
from unittest.mock import Mock

from collaborativeagents.contrast import correction_pairs, infer_contrast
from collaborativeagents.structured import StructuredOutputError


def fixture(enforcement=False, new_draft="B", feedback="TERMINATE"):
    turns = [
        ("assistant", "How can I help you?"), ("user", "Which option is correct?"),
        ("assistant", "The answer is B."), ("user", "When comparing options, I like bullets."),
        ("assistant", "- The answer is B."), ("user", feedback),
    ]
    conversation = [dict(role=role, content=text) for role, text in turns]
    log = [dict(response=message["content"]) for message in conversation[1:]]
    log[2].update(enforce_preferences="True", draft_answer="PRIVATE_OLD_DRAFT")
    log[4].update(enforce_preferences=enforcement, draft_answer=new_draft, reasoning="PRIVATE_REASONING")
    return conversation, log


class ContrastMemoryTests(unittest.TestCase):
    def test_scoped_rule_sourced_only_from_public_window(self):
        pairs = correction_pairs(*fixture())
        self.assertEqual(len(pairs), 1)
        self.assertEqual(pairs[0]["turns"], dict(negative=2, correction=3, positive=4, feedback=5))
        self.assertEqual(pairs[0]["acceptance_signal"], "draft_changed")
        complete = Mock(return_value=json.dumps({"findings": [
            {"pair_index": 0, "scope": "Comparing options", "rule": "Use bullets.",
             "persistence": "cross_task", "evidence": "When comparing options, I like bullets."}]}))
        result = infer_contrast(complete, "older note", pairs)
        self.assertEqual(result["agent_notes"], "older note\n- [Comparing options] Use bullets.")
        prompt = json.dumps(complete.call_args.args[0])
        self.assertNotIn("PRIVATE_", prompt)

    def test_acknowledgment_without_updated_draft(self):
        pair, = correction_pairs(*fixture(new_draft="PRIVATE_OLD_DRAFT", feedback="That's better!"))
        self.assertEqual(pair["acceptance_signal"], "explicit_acknowledgment")

    def test_terminal_silence_rejection_and_missing_evidence(self):
        for conversation, log in [fixture(new_draft="PRIVATE_OLD_DRAFT"), fixture(enforcement="True"),
                                  fixture(enforcement=None)]:
            complete = Mock(side_effect=AssertionError("inference must not run here"))
            pairs = correction_pairs(conversation, log)
            self.assertEqual(pairs, [])
            result = infer_contrast(complete, " prior notes \n", pairs)
            self.assertEqual(result["agent_notes"], " prior notes \n")
            self.assertFalse(result["findings"])
            complete.assert_not_called()
        conversation, log = fixture()
        self.assertEqual(correction_pairs(conversation[:-1], log[:-1]), [])
        self.assertEqual(correction_pairs(conversation, None), [])

    def test_trace_alignment_and_semantic_abstention(self):
        conversation, log = fixture()
        log[1]["response"] = "Some other answer"
        with self.assertRaises(ValueError):
            correction_pairs(conversation, log)
        pairs = correction_pairs(*fixture())
        complete = Mock(return_value='{"findings": []}')
        self.assertEqual(infer_contrast(complete, "prior", pairs)["agent_notes"], "prior")
        complete.return_value = '{"findings":[{"pair_index":2,"scope":"math","rule":"fast"}]}'
        with self.assertRaises(StructuredOutputError):
            infer_contrast(complete, "prior", pairs)

    def test_persistence_requires_supported_cross_task_communication(self):
        pair, = correction_pairs(*fixture())
        local = {**pair, "correction": "Only for this question, use bullets."}
        item = {"pair_index": 0, "scope": "Reasoning", "rule": "Use bullets.",
                "persistence": "cross_task", "evidence": "use bullets."}
        for candidate, finding in [(local, item), (local, {**item, "persistence": "current_task_only"}),
                                   (pair, {**item, "persistence": "insufficient_evidence"}),
                                   (pair, {**item, "evidence": "invented quote"})]:
            complete = Mock(return_value=json.dumps({"findings": [finding]}))
            result = infer_contrast(complete, "prior", [candidate])
            self.assertEqual((result["agent_notes"], result["findings"]), ("prior", []))


class ReflectionPlusOneAuditTests(unittest.TestCase):
    """Reflection+1: audit fields go to the log only; acceptance and note format are unchanged."""

    ACCEPTED = {"pair_index": 0, "scope": "Comparing options", "rule": "Use bullets.",
                "persistence": "cross_task", "evidence": "When comparing options, I like bullets."}

    def test_default_prompt_and_output_unchanged(self):
        pair, = correction_pairs(*fixture())
        complete = Mock(return_value=json.dumps({"findings": [{**self.ACCEPTED, "difference": "bullets"}]}))
        result = infer_contrast(complete, "older note", [pair])
        self.assertNotIn("Audit record", complete.call_args.args[0][0]["content"])
        self.assertEqual(result["findings"], [{"source": "pair", "index": 0, "scope": "Comparing options",
                                               "rule": "Use bullets.", "evidence": self.ACCEPTED["evidence"],
                                               "pair_index": 0}])

    def test_detailed_logs_turns_difference_and_keeps_note_line(self):
        pair, = correction_pairs(*fixture())
        complete = Mock(return_value=json.dumps({"findings": [{**self.ACCEPTED, "difference": "plain -> bullets"}]}))
        result = infer_contrast(complete, "older note", [pair], detailed=True)
        self.assertIn("Audit record", complete.call_args.args[0][0]["content"])
        self.assertEqual(result["agent_notes"], "older note\n- [Comparing options] Use bullets.")
        finding, = result["findings"]
        self.assertEqual(finding["source"], "pair")
        self.assertEqual(finding["turns"], dict(negative=2, correction=3, positive=4, feedback=5))
        self.assertEqual(finding["difference"], "plain -> bullets")

    def test_detailed_fields_are_optional(self):
        pair, = correction_pairs(*fixture())
        complete = Mock(return_value=json.dumps({"findings": [self.ACCEPTED]}))
        result = infer_contrast(complete, "older note", [pair], detailed=True)
        self.assertEqual(result["agent_notes"], "older note\n- [Comparing options] Use bullets.")
        self.assertNotIn("difference", result["findings"][0])
        self.assertEqual(complete.call_count, 1)

    def test_detailed_rejections_keep_scope_and_reason_without_note_change(self):
        pair, = correction_pairs(*fixture())
        local = {**self.ACCEPTED, "persistence": "current_task_only", "scope": "this comparison",
                 "difference": "plain -> bullets"}
        invented = {**self.ACCEPTED, "evidence": "invented quote"}
        complete = Mock(return_value=json.dumps({"findings": [local, invented]}))
        result = infer_contrast(complete, "prior", [pair], detailed=True)
        self.assertEqual((result["agent_notes"], result["findings"]), ("prior", []))
        first, second = result["rejected_findings"]
        self.assertEqual((first["persistence"], first["scope"], first["difference"]),
                         ("current_task_only", "this comparison", "plain -> bullets"))
        self.assertEqual(first["turns"]["correction"], 3)
        self.assertEqual(second["reason"], "evidence quote not found")

    def test_detailed_zero_evidence_makes_no_call(self):
        complete = Mock(side_effect=AssertionError("inference must not run here"))
        result = infer_contrast(complete, "prior", [], [], detailed=True)
        self.assertEqual(result["agent_notes"], "prior")
        complete.assert_not_called()


if __name__ == "__main__":
    unittest.main()
