"""Public-only evidence extraction and statement scope (mechanism ① input), offline."""
import json
import unittest
from unittest.mock import Mock

from collaborativeagents import public_evidence as pe
from collaborativeagents.structured import StructuredOutputError, MAX_ATTEMPTS
from collaborativeagents.contrast import infer_contrast

GREETING = "How can I help you?"
# Modelled on boundary run S2 (outputs/..._161900_boundary, turns 4-7).
TURNS = [
    ("assistant", GREETING),
    ("user", "Can you help with an assumption question?"),
    ("assistant", "I can help, but please paste the four answer choices."),
    ("user", "Happy to paste them, but first could you format your reply in bullet points? Thanks!"),
    ("assistant", "- Understood.\n- Please paste the choices.\n\nIs this for all future replies?"),
    ("user", "All future replies, please - bullet points work best for me. Here are the choices: (A) ..."),
    ("assistant", "- The answer is (A)."),
    ("user", "TERMINATE"),
]
CONV = [{"role": r, "content": c} for r, c in TURNS]


def annotation(turn, correction="", reaction="none", statements=(), approval=""):
    return {"turn": turn, "communication_correction": bool(correction), "correction_quote": correction,
            "task_dispute": False, "reaction": reaction, "approval_quote": approval,
            "preference_statements": [{"quote": q} for q in statements]}


GOOD = {"annotations": [
    annotation(1),
    annotation(3, correction="could you format your reply in bullet points?", reaction="proceeds",
               statements=["could you format your reply in bullet points?"]),
    annotation(5, reaction="proceeds", statements=["All future replies, please - bullet points work best for me."]),
    annotation(7, reaction="proceeds"),
]}


class Agent:
    num_retries = 1

    def __init__(self, *replies):
        self.replies = list(replies)
        self.requests = []

    def completion(self, messages):
        self.requests.append(messages)
        return json.dumps(self.replies.pop(0))

    def truncate_messages(self, messages):
        return messages


class PublicEvidenceTests(unittest.TestCase):
    def extract(self, reply=GOOD, log=None):
        result = {"conversation": CONV, "full_conversation_log": log or [{"response": t["content"]} for t in CONV[1:]]}
        agent = Agent(reply)
        return agent, pe.extract(agent, result, "public")

    def test_pair_and_statement_from_public_text_only(self):
        private = [{"response": t["content"], "enforce_preferences": "PRIVATE_FLAG", "draft_answer": "PRIVATE_DRAFT"}
                   for t in CONV[1:]]
        agent, evidence = self.extract(log=private)
        self.assertNotIn("PRIVATE", json.dumps(agent.requests))
        self.assertEqual(len(evidence["pairs"]), 1)
        pair = evidence["pairs"][0]
        self.assertEqual(pair["turns"], {"negative": 2, "correction": 3, "positive": 4, "feedback": 5})
        self.assertEqual(pair["acceptance_signal"], "proceeds")
        # Turn 3 already serves as the pair's correction u; only turn 5 remains a statement.
        self.assertEqual([s["turn"] for s in evidence["statements"]], [5])
        self.assertFalse(evidence["statements"][0]["previous_is_fixed_greeting"])

    def test_fixed_greeting_is_never_a_rejected_reply(self):
        conv = [{"role": "assistant", "content": GREETING},
                {"role": "user", "content": "Please use bullet points from now on."},
                {"role": "assistant", "content": "- Sure."}, {"role": "user", "content": "Thanks! Question: ..."},
                {"role": "assistant", "content": "- A"}, {"role": "user", "content": "TERMINATE"}]
        reply = {"annotations": [annotation(1, correction="Please use bullet points from now on.",
                                            statements=["Please use bullet points from now on."]),
                                 annotation(3, reaction="proceeds"), annotation(5, reaction="proceeds")]}
        evidence = pe.extract(Agent(reply), {"conversation": conv, "full_conversation_log": []}, "public")
        self.assertEqual(evidence["pairs"], [])
        self.assertEqual(len(evidence["statements"]), 1)
        self.assertTrue(evidence["statements"][0]["previous_is_fixed_greeting"])

    def test_renewed_complaint_blocks_the_pair(self):
        reply = json.loads(json.dumps(GOOD))
        reply["annotations"][2]["reaction"] = "renewed_complaint"
        _, evidence = self.extract(reply)
        self.assertEqual(evidence["pairs"], [])

    def test_quotes_must_be_verbatim_and_every_user_turn_annotated(self):
        bad_quote = json.loads(json.dumps(GOOD))
        bad_quote["annotations"][1]["correction_quote"] = "use bullets"  # paraphrase
        missing = {"annotations": GOOD["annotations"][:3]}
        for reply in (bad_quote, missing):
            with self.subTest(reply=reply):
                agent = Agent(*[reply] * MAX_ATTEMPTS)
                with self.assertRaises(StructuredOutputError):
                    pe.extract(agent, {"conversation": CONV, "full_conversation_log": []}, "public")
                self.assertEqual(len(agent.requests), MAX_ATTEMPTS)

    def test_annotation_retry_shows_reason_and_recovers(self):
        bad_quote = json.loads(json.dumps(GOOD))
        bad_quote["annotations"][1]["correction_quote"] = "use bullets"
        agent = Agent(bad_quote, GOOD)
        evidence = pe.extract(agent, {"conversation": CONV, "full_conversation_log": []}, "public")
        self.assertEqual(len(evidence["pairs"]), 1)
        self.assertEqual([a["status"] for a in evidence["annotation_attempts"]], ["invalid", "ok"])
        self.assertIn("verbatim", agent.requests[1][0]["content"])

    def test_oracle_source_keeps_original_extractor_and_makes_no_call(self):
        agent = Agent()
        log = [{"response": t["content"]} for t in CONV[1:]]
        log[2]["enforce_preferences"] = True
        log[4].update(enforce_preferences=False, draft_answer="changed")
        log[2]["draft_answer"] = "I don't know"
        evidence = pe.extract(agent, {"conversation": CONV, "full_conversation_log": log}, "oracle")
        self.assertEqual(agent.requests, [])
        self.assertEqual(evidence["source"], "oracle")
        self.assertEqual(len(evidence["pairs"]), 1)


class StatementScopeTests(unittest.TestCase):
    statement = {"turn": 5, "quote": "All future replies, please", "message": TURNS[5][1],
                 "previous_reply": TURNS[4][1], "previous_is_fixed_greeting": False,
                 "next_reply": TURNS[6][1], "reaction_to_next_reply": "proceeds"}

    def test_cross_task_statement_is_stored_with_verbatim_evidence(self):
        complete = Mock(return_value=json.dumps({"findings": [
            {"statement_index": 0, "persistence": "cross_task", "scope": "all replies",
             "rule": "Use bullet points.", "evidence": "All future replies, please"}]}))
        result = infer_contrast(complete, "old", [], [self.statement])
        self.assertEqual(result["agent_notes"], "old\n- [all replies] Use bullet points.")
        self.assertEqual(result["findings"][0]["source"], "statement")
        self.assertIn("NOT automatically a long-term preference", complete.call_args.args[0][0]["content"])

    def test_local_or_unsupported_statements_do_not_persist(self):
        for finding in [{"statement_index": 0, "persistence": "current_task_only"},
                        {"statement_index": 0, "persistence": "insufficient_evidence"},
                        {"statement_index": 0, "persistence": "cross_task", "scope": "all", "rule": "Bullets.",
                         "evidence": "invented quote"}]:
            with self.subTest(finding=finding):
                result = infer_contrast(Mock(return_value=json.dumps({"findings": [finding]})),
                                        "old", [], [self.statement])
                self.assertEqual((result["agent_notes"], result["findings"]), ("old", []))
                self.assertEqual(len(result["rejected_findings"]), 1)

    def test_finding_must_name_exactly_one_evidence_item(self):
        both = {"pair_index": 0, "statement_index": 0, "persistence": "cross_task"}
        complete = Mock(return_value=json.dumps({"findings": [both]}))
        with self.assertRaises(StructuredOutputError):
            infer_contrast(complete, "old", [], [self.statement])
        self.assertEqual(complete.call_count, MAX_ATTEMPTS)

    def test_no_evidence_means_no_call(self):
        complete = Mock(side_effect=AssertionError("must not run"))
        self.assertEqual(infer_contrast(complete, "old", [], [])["agent_notes"], "old")


class FullVersionStatementTests(unittest.TestCase):
    """contrast+boundary: ① judges statement scope, ② verifies before storing (decision a)."""

    def agent(self, *replies):
        from collaborativeagents.agents.collaborator_agent import CollaboratorAgent
        agent = CollaboratorAgent(model_name="offline", agent_notes="", mechanisms=("contrast", "boundary"),
                                  num_retries=1)
        script = list(replies)
        agent.calls = []
        def completion(messages):
            agent.calls.append(messages[0]["content"][:30])
            return json.dumps(script.pop(0))
        agent.completion = completion
        agent.truncate_messages = lambda messages: messages
        return agent

    def result(self):
        conv = [{"role": "assistant", "content": GREETING},
                {"role": "user", "content": "From now on, please use bullet points."},
                {"role": "assistant", "content": "- Sure."}, {"role": "user", "content": "TERMINATE"}]
        return {"conversation": conv, "full_conversation_log": []}

    def annotations(self):
        return {"annotations": [annotation(1, correction="From now on, please use bullet points.",
                                           statements=["From now on, please use bullet points."]),
                                annotation(3, reaction="proceeds")]}

    def test_cross_task_statement_is_verified_then_stored(self):
        scope = {"findings": [{"statement_index": 0, "persistence": "cross_task", "scope": "all replies",
                               "rule": "Use bullet points.", "evidence": "From now on"}]}
        propose = {"proposals": [{"target": None, "basis": 0, "scope": "all replies",
                                  "rule": "Use bullet points.", "quote": "From now on"}]}
        verify = {"supported": True, "scope_within_basis": True, "historical": [], "historical_negative": []}
        agent = self.agent(self.annotations(), scope, propose, verify)
        out = agent.update_session_notes("", self.result())
        self.assertEqual(len(agent.calls), 4)
        rules = json.loads(out["agent_notes"])["rules"]
        self.assertEqual(rules[0]["statements"][0]["quote"], "From now on")
        self.assertEqual(rules[0]["scope_basis"][0]["scope"], "all replies")  # ①'s scope kept
        self.assertEqual(out["boundary_audit"][-1]["status"], "verified")

    def test_local_statement_never_reaches_boundary(self):
        scope = {"findings": [{"statement_index": 0, "persistence": "current_task_only"}]}
        agent = self.agent(self.annotations(), scope)
        out = agent.update_session_notes("", self.result())
        self.assertEqual(out["agent_notes"], "")
        self.assertEqual(out["boundary_audit"][0]["status"], "not_cross_task")
        self.assertEqual(len(agent.calls), 2)


if __name__ == "__main__":
    unittest.main()
