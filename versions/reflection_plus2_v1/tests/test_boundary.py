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
SCOPE = "answers to the user's questions"
CANDIDATE = {"target": None, "basis": None, "scope": SCOPE,
             "rule": "Answer the question without offering unrelated tasks.",
             "negative_excerpt": "I can make you a study plan as well.", "positive_excerpt": "The answer is D."}
PASS = {"supported": True, "excludes_negative": True, "allows_positive": True, "historical": []}
# One cross-task finding of mechanism ① (full version), used as the binding scope basis.
FINDING = {"source": "pair", "index": 0, "pair_index": 0, "scope": "comparisons of options",
           "rule": "Use bullet points.", "evidence": "Please answer only the question I asked."}
SCOPED = dict(CANDIDATE, basis=0, scope="comparisons of options")
SCOPED_PASS = dict(PASS, scope_within_basis=True)


class Replies:
    def __init__(self, *values):
        self.values = list(values)
        self.data = []

    def __call__(self, messages):
        self.data.append(json.loads(messages[-1]["content"]))
        if not self.values:
            raise AssertionError("Unexpected model call")
        return json.dumps(self.values.pop(0))


def first_update():
    return update_boundaries("Legacy style preference", [PAIR],
                             Replies({"proposals": [CANDIDATE]}, PASS))["agent_notes"]


class BoundaryTests(unittest.TestCase):
    def test_attached_evidence_stays_out_of_answer_prompt(self):
        notes = first_update()
        rule = json.loads(notes)["rules"][0]
        stored = rule["examples"][0]
        self.assertEqual(stored["negative_excerpt"], CANDIDATE["negative_excerpt"])
        self.assertEqual(stored["turns"], PAIR["turns"])
        self.assertEqual(rule["scope"], SCOPE)
        view = render_rules(notes)
        self.assertIn(f"[{SCOPE}] {CANDIDATE['rule']}", view)
        self.assertIn("Legacy style preference", view)
        self.assertNotIn(CANDIDATE["negative_excerpt"], view)
        self.assertNotIn(CANDIDATE["positive_excerpt"], view)

    def test_no_evidence_preserves_legacy_bytes_and_makes_no_call(self):
        old = ' { "agent_notes": "Prefer a summary." } '
        self.assertEqual(update_boundaries(old, [], Replies())["agent_notes"], old)
        self.assertEqual(render_rules(old), old)

    def test_failed_checks_preserve_previous_rule_and_all_examples(self):
        previous = first_update()
        propose = {"proposals": [dict(CANDIDATE, target=0, rule="Never offer additional help.")]}
        negative_ok = [{"id": "0.0", "still_excluded": True}]
        failures = [
            dict(PASS, historical=[{"id": "0.0", "compatible": False}], historical_negative=negative_ok),
            dict(PASS, historical_negative=negative_ok),  # missing historical verdict
            dict(PASS, excludes_negative=False, historical=[{"id": "0.0", "compatible": True}],
                 historical_negative=negative_ok),
            dict(PASS, historical=[{"id": "unknown", "compatible": True}], historical_negative=negative_ok),
        ]
        for verdict in failures:
            with self.subTest(verdict=verdict):
                mock = Replies(propose, verdict)
                updated = update_boundaries(previous, [PAIR], mock)
                self.assertEqual(updated["agent_notes"], previous)
                self.assertIsNone(mock.data[0]["scope_basis"])
                self.assertEqual(mock.data[1]["historical_positives"][0]["accepted_excerpt"], PAIR["positive"])
                self.assertEqual(updated["boundary_audit"][0]["status"], "failed_boundary_check")

    def test_successful_revision_retains_old_evidence(self):
        previous = first_update()
        next_pair = dict(PAIR, positive="D is the answer.", feedback="Thanks!")
        candidate = dict(CANDIDATE, target=0, positive_excerpt="D is the answer.",
                         rule="Keep recommendations scoped to the user's request.")
        verdict = dict(PASS, historical=[{"id": "0.0", "compatible": True}],
                       historical_negative=[{"id": "0.0", "still_excluded": True}])
        updated = update_boundaries(previous, [next_pair], Replies({"proposals": [candidate]}, verdict))
        rule = json.loads(updated["agent_notes"])["rules"][0]
        self.assertEqual(rule["rule"], candidate["rule"])
        self.assertEqual([x["positive_excerpt"] for x in rule["examples"]], [PAIR["positive"], next_pair["positive"]])

    def test_fabricated_excerpt_invalid_target_or_missing_scope_cannot_change_memory(self):
        for bad in (dict(CANDIDATE, positive_excerpt="fabrication"), dict(CANDIDATE, target=-1),
                    dict(CANDIDATE, scope="")):
            with self.subTest(bad=bad):
                updated = update_boundaries("", [PAIR], Replies({"proposals": [bad]}))
                self.assertEqual(updated["agent_notes"], "")

    def test_revision_must_still_exclude_old_negatives(self):
        previous = first_update()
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
        previous = first_update()
        other = dict(CANDIDATE, rule="Use bullet points.")
        mock = Replies({"proposals": [other]}, dict(PASS, historical=[{"id": "0.0", "compatible": True}]))
        updated = update_boundaries(previous, [PAIR], mock)
        self.assertEqual(mock.data[1]["historical_negatives"], [])
        self.assertEqual(len(json.loads(updated["agent_notes"])["rules"]), 2)


class ScopeBasisTests(unittest.TestCase):
    """Full version: ①'s scope is binding on ② and stored with the rule (2026-12-02)."""

    def test_contrast_scope_is_sent_checked_and_stored(self):
        mock = Replies({"proposals": [SCOPED]}, SCOPED_PASS)
        updated = update_boundaries("", [PAIR], mock, scope_basis=[FINDING])
        self.assertEqual(mock.data[0]["scope_basis"][0]["scope"], "comparisons of options")
        self.assertEqual(mock.data[1]["scope_basis"]["contrast_finding"]["scope"], "comparisons of options")
        rule = json.loads(updated["agent_notes"])["rules"][0]
        self.assertEqual(rule["scope"], "comparisons of options")
        self.assertEqual(rule["scope_basis"][0]["scope"], "comparisons of options")
        self.assertEqual(rule["scope_basis"][0]["evidence"], FINDING["evidence"])
        self.assertEqual(rule["scope_basis"][0]["from"], {"pair_turns": PAIR["turns"]})
        audit = updated["boundary_audit"][0]
        self.assertEqual((audit["scope"], audit["contrast_scope"]), ("comparisons of options", "comparisons of options"))

    def test_scope_wider_than_basis_is_rejected(self):
        wider = dict(SCOPED, scope="every reply", rule="Always use bullet points in every reply.")
        for verdict in (dict(SCOPED_PASS, scope_within_basis=False), PASS):  # false, or missing
            with self.subTest(verdict=verdict):
                updated = update_boundaries("", [PAIR], Replies({"proposals": [wider]}, verdict), scope_basis=[FINDING])
                self.assertEqual(updated["agent_notes"], "")
                self.assertEqual(updated["boundary_audit"][0]["status"], "failed_boundary_check")

    def test_proposal_must_cite_a_contrast_finding_when_basis_given(self):
        for bad in (dict(SCOPED, basis=None), dict(SCOPED, basis=3), dict(SCOPED, basis="0")):
            with self.subTest(bad=bad):
                updated = update_boundaries("", [PAIR], Replies({"proposals": [bad]}), scope_basis=[FINDING])
                self.assertEqual(updated["agent_notes"], "")
                self.assertEqual(updated["boundary_audit"][0]["status"], "invalid_target_scope_basis_or_excerpt")

    def test_revision_checker_sees_previous_scopes(self):
        notes = update_boundaries("", [PAIR], Replies({"proposals": [SCOPED]}, SCOPED_PASS),
                                  scope_basis=[FINDING])["agent_notes"]
        later = dict(FINDING, scope="comparisons of options in math answers")
        revision = dict(SCOPED, target=0, scope="comparisons of options")
        verdict = dict(SCOPED_PASS, historical=[{"id": "0.0", "compatible": True}],
                       historical_negative=[{"id": "0.0", "still_excluded": True}])
        mock = Replies({"proposals": [revision]}, verdict)
        updated = update_boundaries(notes, [dict(PAIR, positive="The answer is D. That is all.")], mock, scope_basis=[later])
        sent = mock.data[1]["scope_basis"]
        self.assertEqual(sent["contrast_finding"]["scope"], "comparisons of options in math answers")
        self.assertIn("comparisons of options", sent["target_previous_scopes"])
        rule = json.loads(updated["agent_notes"])["rules"][0]
        self.assertEqual([b["scope"] for b in rule["scope_basis"]],
                         ["comparisons of options", "comparisons of options in math answers"])


STATEMENT = {"turn": 5, "quote": "All future replies, please", "previous_reply": "...",
             "message": "All future replies, please - bullet points work best for me.", "next_reply": "- (A)"}
STATEMENT_FINDING = {"source": "statement", "index": 0, "scope": "all replies", "rule": "Use bullets",
                     "evidence": "All future replies, please"}
STATEMENT_PROPOSAL = {"target": None, "basis": 0, "scope": "all replies",
                      "rule": "Use bullet points.", "quote": "All future replies, please"}
STATEMENT_PASS = {"supported": True, "scope_within_basis": True, "historical": [], "historical_negative": []}


class StatementBoundaryTests(unittest.TestCase):
    def test_statement_supports_rule_without_becoming_an_example(self):
        mock = Replies({"proposals": [STATEMENT_PROPOSAL]}, STATEMENT_PASS)
        updated = update_from_statements("", [STATEMENT], mock, [STATEMENT_FINDING])
        rule = json.loads(updated["agent_notes"])["rules"][0]
        self.assertEqual(rule["examples"], [])
        self.assertEqual(rule["statements"][0]["quote"], "All future replies, please")
        self.assertEqual(rule["scope_basis"][0]["from"], {"statement_turn": 5})
        self.assertEqual(updated["boundary_audit"][0]["status"], "verified")
        self.assertIn("[all replies] Use bullet points.", render_rules(updated["agent_notes"]))

    def test_statement_rule_must_respect_history_and_scope(self):
        previous = first_update()
        proposal = dict(STATEMENT_PROPOSAL, target=0, rule="Add a study plan to every reply.")
        ok_pos, ok_neg = [{"id": "0.0", "compatible": True}], [{"id": "0.0", "still_excluded": True}]
        for verdict in (dict(STATEMENT_PASS, historical=[{"id": "0.0", "compatible": False}], historical_negative=ok_neg),
                        dict(STATEMENT_PASS, historical=ok_pos, historical_negative=[{"id": "0.0", "still_excluded": False}]),
                        dict(STATEMENT_PASS, supported=False, historical=ok_pos, historical_negative=ok_neg),
                        dict(STATEMENT_PASS, scope_within_basis=False, historical=ok_pos, historical_negative=ok_neg)):
            with self.subTest(verdict=verdict):
                updated = update_from_statements(previous, [STATEMENT], Replies({"proposals": [proposal]}, verdict),
                                                 [STATEMENT_FINDING])
                self.assertEqual(updated["agent_notes"], previous)

    def test_statement_quote_must_be_verbatim(self):
        bad = dict(STATEMENT_PROPOSAL, quote="always use bullets")
        updated = update_from_statements("", [STATEMENT], Replies({"proposals": [bad]}), [STATEMENT_FINDING])
        self.assertEqual(updated["agent_notes"], "")
        self.assertEqual(updated["boundary_audit"][0]["status"], "invalid_target_scope_basis_or_quote")


# Reflection+2 record-only additions (2026-12-04). DS runs these; Claude has not executed them.
MARKER = "SOURCE-MARKER-reflection-plus-2"
SOURCE = {"session_index": 7, "evidence_source": MARKER}
REVISION = dict(CANDIDATE, target=0, rule="Answer only the question that was asked.")


class RawReplies:
    """Returns given raw strings (or JSON-encoded objects) and keeps every full request."""

    def __init__(self, *values):
        self.values = list(values)
        self.requests = []

    def __call__(self, messages):
        self.requests.append(json.dumps(messages, ensure_ascii=False))
        if not self.values:
            raise AssertionError("Unexpected model call")
        value = self.values.pop(0)
        return value if isinstance(value, str) else json.dumps(value)


def _history_pass():
    """Passing verdict for a revision of rule 0 with one historical example."""
    return dict(PASS, historical=[{"id": "0.0", "compatible": True}],
                historical_negative=[{"id": "0.0", "still_excluded": True}])


def _keys(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from _keys(item)
    elif isinstance(value, list):
        for item in value:
            yield from _keys(item)


class ReflectionPlus2RecordTests(unittest.TestCase):
    def test_source_is_stored_but_never_sent_to_a_model(self):
        first = RawReplies({"proposals": [CANDIDATE]}, PASS)
        notes = update_boundaries("", [PAIR], first, source=SOURCE)["agent_notes"]
        stored = json.loads(notes)["rules"][0]["examples"][0]
        self.assertEqual(stored["source"], SOURCE)
        second = RawReplies({"proposals": [REVISION]}, _history_pass())
        update_boundaries(notes, [PAIR], second, source=SOURCE)
        self.assertEqual(len(second.requests), 2)  # the check saw the stored example as history
        for request in first.requests + second.requests:
            self.assertNotIn(MARKER, request)
            for message in json.loads(request):
                try:
                    payload = json.loads(message["content"])
                except ValueError:
                    continue  # system instruction text
                self.assertNotIn("source", set(_keys(payload)))
        self.assertNotIn(MARKER, render_rules(notes))

    def test_model_inputs_are_byte_identical_with_and_without_source(self):
        runs = []
        for source in (None, SOURCE):
            first = RawReplies({"proposals": [CANDIDATE]}, PASS)
            notes = update_boundaries("", [PAIR], first, source=source)["agent_notes"]
            second = RawReplies({"proposals": [REVISION]}, _history_pass())
            update_boundaries(notes, [PAIR], second, source=source)
            runs.append(first.requests + second.requests)
        self.assertEqual(len(runs[0]), 4)
        self.assertEqual(runs[0], runs[1])

    def test_default_example_has_no_source_key(self):
        notes = first_update()
        self.assertNotIn("source", json.loads(notes)["rules"][0]["examples"][0])

    def test_parse_failed_is_recorded_without_retry_or_other_change(self):
        fenced = "```json\n" + json.dumps({"proposals": [CANDIDATE]}) + "\n```"
        mock = RawReplies(fenced)
        updated = update_boundaries("", [PAIR], mock)
        self.assertEqual(len(mock.requests), 1)  # no retry
        self.assertEqual(updated["agent_notes"], "")
        entry, = updated["boundary_audit"]
        self.assertEqual((entry["status"], entry["parse_stage"], entry["parse_failed"]),
                         ("invalid_proposals", "propose", True))

        mock = RawReplies({"proposals": [CANDIDATE]}, "not json")
        updated = update_boundaries("", [PAIR], mock)
        self.assertEqual(len(mock.requests), 2)
        self.assertEqual(updated["agent_notes"], "")
        entry, = updated["boundary_audit"]
        self.assertEqual((entry["status"], entry["verdict"], entry["parse_stage"], entry["parse_failed"]),
                         ("failed_boundary_check", {}, "check", True))

        updated = update_boundaries("", [PAIR], RawReplies({"proposals": []}))
        entry, = updated["boundary_audit"]
        self.assertEqual((entry["status"], entry["parse_failed"]), ("no_candidate", False))

    def test_change_kind_is_recorded(self):
        notes = update_boundaries("", [PAIR], RawReplies({"proposals": [CANDIDATE]}, PASS))
        self.assertEqual(notes["boundary_audit"][0]["change"], "new_rule")
        self.assertFalse(notes["boundary_audit"][0]["parse_failed"])
        notes = notes["agent_notes"]
        other = dict(PAIR, feedback="Thanks, that works.")
        same = update_boundaries(notes, [other], RawReplies({"proposals": [dict(CANDIDATE, target=0)]},
                                                             _history_pass()))
        self.assertEqual(same["boundary_audit"][0]["change"], "evidence_attached")
        revised = update_boundaries(notes, [PAIR], RawReplies({"proposals": [REVISION]}, _history_pass()))
        self.assertEqual(revised["boundary_audit"][0]["change"], "revised_rule")


if __name__ == "__main__":
    unittest.main()
