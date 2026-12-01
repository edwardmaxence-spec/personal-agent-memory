import json
import unittest

from collaborativeagents.boundary import render_rules, update_boundaries, update_from_statements


PAIR = {
    "negative": "The answer is D. I can make you a study plan as well.",
    "correction": "Please answer only the question I asked.",
    "positive": "The answer is D.",
    "feedback": "That is what I needed.",
    "turns": {"negative": 2, "correction": 3, "positive": 4, "feedback": 5},
    "acceptance_signal": "explicit_acknowledgment",
}
CANDIDATE = {"target": None, "rule": "Answer the question without offering unrelated tasks.",
             "negative_excerpt": "I can make you a study plan as well.", "positive_excerpt": "The answer is D."}
PASS = {"supported": True, "excludes_negative": True, "allows_positive": True, "historical": []}


class Replies:
    def __init__(self, *values):
        self.values = list(values)
        self.data = []

    def __call__(self, messages):
        self.data.append(json.loads(messages[-1]["content"]))
        if not self.values:
            raise AssertionError("Unexpected model call")
        return json.dumps(self.values.pop(0))


class BoundaryTests(unittest.TestCase):
    def first_update(self):
        return update_boundaries("Legacy style preference", [PAIR],
            Replies({"proposals": [CANDIDATE]}, PASS))["agent_notes"]

    def test_attached_evidence_stays_out_of_answer_prompt(self):
        notes = self.first_update()
        stored = json.loads(notes)["rules"][0]["examples"][0]
        self.assertEqual(stored["negative_excerpt"], CANDIDATE["negative_excerpt"])
        self.assertEqual(stored["turns"], PAIR["turns"])
        view = render_rules(notes)
        self.assertIn(CANDIDATE["rule"], view)
        self.assertIn("Legacy style preference", view)
        self.assertNotIn(CANDIDATE["negative_excerpt"], view)
        self.assertNotIn(CANDIDATE["positive_excerpt"], view)

    def test_no_evidence_preserves_legacy_bytes_and_makes_no_call(self):
        old = ' { "agent_notes": "Prefer a summary." } '
        self.assertEqual(update_boundaries(old, [], Replies())["agent_notes"], old)
        self.assertEqual(render_rules(old), old)

    def test_failed_checks_preserve_previous_rule_and_all_examples(self):
        previous = self.first_update()
        propose = {"proposals": [dict(CANDIDATE, target=0, rule="Never offer additional help.")]}
        failures = [
            dict(PASS, historical=[{"id": "0.0", "compatible": False}]),  # historical conflict
            PASS,  # missing historical verdict
            dict(PASS, excludes_negative=False, historical=[{"id": "0.0", "compatible": True}]),
            dict(PASS, historical=[{"id": "unknown", "compatible": True}]),
        ]
        for verdict in failures:
            with self.subTest(verdict=verdict):
                mock = Replies(propose, verdict)
                updated = update_boundaries(previous, [PAIR], mock, suggested_rules="Candidate only")
                self.assertEqual(updated["agent_notes"], previous)
                self.assertEqual(mock.data[0]["unverified_suggestion"], "Candidate only")
                self.assertEqual(mock.data[1]["historical_positives"][0]["accepted_excerpt"], PAIR["positive"])

    def test_successful_revision_retains_old_evidence(self):
        previous = self.first_update()
        next_pair = dict(PAIR, positive="D is the answer.", feedback="Thanks!")
        candidate = dict(CANDIDATE, target=0, positive_excerpt="D is the answer.",
                         rule="Keep recommendations scoped to the user's request.")
        verdict = dict(PASS, historical=[{"id": "0.0", "compatible": True}],
                       historical_negative=[{"id": "0.0", "still_excluded": True}])
        updated = update_boundaries(previous, [next_pair], Replies({"proposals": [candidate]}, verdict))
        rule = json.loads(updated["agent_notes"])["rules"][0]
        self.assertEqual(rule["rule"], candidate["rule"])
        self.assertEqual([x["positive_excerpt"] for x in rule["examples"]], [PAIR["positive"], next_pair["positive"]])

    def test_fabricated_excerpt_and_invalid_target_cannot_change_memory(self):
        for bad in (dict(CANDIDATE, positive_excerpt="fabrication"), dict(CANDIDATE, target=-1)):
            updated = update_boundaries("", [PAIR], Replies({"proposals": [bad]}))
            self.assertEqual(updated["agent_notes"], "")


    def test_revision_must_still_exclude_old_negatives(self):
        previous = self.first_update()
        next_pair = dict(PAIR, positive="D is the answer.", feedback="Thanks!")
        candidate = dict(CANDIDATE, target=0, positive_excerpt="D is the answer.",
                         rule="Short related offers are fine.")
        base = dict(PASS, historical=[{"id": "0.0", "compatible": True}])
        for verdict in (dict(base, historical_negative=[{"id": "0.0", "still_excluded": False}]),
                        base):  # missing negative verdict
            with self.subTest(verdict=verdict):
                mock = Replies({"proposals": [candidate]}, verdict)
                updated = update_boundaries(previous, [next_pair], mock)
                self.assertEqual(updated["agent_notes"], previous)
                sent = mock.data[1]["historical_negatives"]
                self.assertEqual(sent[0]["rejected_excerpt"], CANDIDATE["negative_excerpt"])

    def test_new_rule_has_no_negatives_to_recheck(self):
        previous = self.first_update()
        other = dict(CANDIDATE, rule="Use bullet points.")
        mock = Replies({"proposals": [other]}, dict(PASS, historical=[{"id": "0.0", "compatible": True}]))
        updated = update_boundaries(previous, [PAIR], mock)
        self.assertEqual(mock.data[1]["historical_negatives"], [])
        self.assertEqual(len(json.loads(updated["agent_notes"])["rules"]), 2)


STATEMENT = {"turn": 5, "quote": "All future replies, please", "previous_reply": "...",
             "message": "All future replies, please - bullet points work best for me.", "next_reply": "- (A)"}


class StatementBoundaryTests(unittest.TestCase):
    def test_statement_supports_rule_without_becoming_an_example(self):
        proposal = {"target": None, "rule": "Use bullet points in all replies.", "quote": "All future replies, please"}
        mock = Replies({"proposals": [proposal]}, {"supported": True, "historical": [], "historical_negative": []})
        updated = update_from_statements("", [STATEMENT], mock, [{"rule": "Use bullets"}])
        rule = json.loads(updated["agent_notes"])["rules"][0]
        self.assertEqual(rule["examples"], [])
        self.assertEqual(rule["statements"][0]["quote"], "All future replies, please")
        self.assertEqual(updated["boundary_audit"][0]["status"], "verified")
        self.assertIn("Use bullet points", render_rules(updated["agent_notes"]))

    def test_statement_rule_must_respect_history(self):
        previous = BoundaryTests.first_update(None)
        proposal = {"target": 0, "rule": "Add a study plan to every reply.", "quote": "All future replies, please"}
        for verdict in ({"supported": True, "historical": [{"id": "0.0", "compatible": False}],
                         "historical_negative": [{"id": "0.0", "still_excluded": True}]},
                        {"supported": True, "historical": [{"id": "0.0", "compatible": True}],
                         "historical_negative": [{"id": "0.0", "still_excluded": False}]},
                        {"supported": False, "historical": [{"id": "0.0", "compatible": True}],
                         "historical_negative": [{"id": "0.0", "still_excluded": True}]}):
            with self.subTest(verdict=verdict):
                updated = update_from_statements(previous, [STATEMENT], Replies({"proposals": [proposal]}, verdict), [])
                self.assertEqual(updated["agent_notes"], previous)

    def test_statement_quote_must_be_verbatim(self):
        bad = {"target": None, "rule": "Use bullets.", "quote": "always use bullets"}
        updated = update_from_statements("", [STATEMENT], Replies({"proposals": [bad]}), [])
        self.assertEqual(updated["agent_notes"], "")
        self.assertEqual(updated["boundary_audit"][0]["status"], "invalid_target_or_quote")


if __name__ == "__main__":
    unittest.main()
