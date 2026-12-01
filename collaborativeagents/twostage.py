"""Separate solving from preference-guided presentation for one public turn."""
from copy import deepcopy
import json
import re


TASK_VIEW = """Prepare a task-only view of the public conversation. Decide whether
the assistant has enough information to answer the current substantive question.
Copy the necessary question, choices, conditions, and requested substantive method
(e.g. a proof by induction) as VERBATIM spans. Include the latest substantive
correction. For a turn that asks only for a different presentation of the previous
answer, retain the underlying task. Omit social exchanges and constraints on tone,
length, number of displayed steps, and formatting. Separate a task and a formatting
request in the same sentence by copying just the task clause. Use earlier
assistant text only if needed to resolve what the user refers to. Do not solve.
Return JSON {"spans":[{"turn":0,"text":"exact excerpt"}],"ready":true} or,
if the information is insufficient, set ready to false and include a nonempty
"question" asking for the missing fact. Turn indices are zero-based."""

SOLVE = """Solve the task using the public excerpts, listed in conversational order.
Respect constraints on the problem itself and check the result. If insufficient
information remains, ask a clarifying question instead of guessing. Return JSON
{"kind":"answer","conclusion":"the exact final answer","explanation":"a concise
justification"} or {"kind":"clarify","conclusion":"the specific question",
"explanation":""}. For questions asking for one letter A through D, put only
that letter in conclusion. Put no new answer choice in the explanation."""

PRESENT = """Express the supplied draft in the user's preferred style and language.
Use relevant presentation preferences in the conversation and the notes. Preserve
the facts, inference and conclusion. Never solve the task again or replace the
clarifying question with a guess. Copy "locked" exactly into "locked". In "text"
put [[LOCKED]] exactly once, on a dedicated line for the conclusion or question.
That line may include a bullet, an Answer:/Result:/Question: label and terminal
punctuation. Put greetings and explanations on separate lines. Use the marker
for the conclusion, never state an alternative. You may rephrase, arrange
or shorten the explanation. Return JSON {"locked":"...","text":"...[[LOCKED]]..."}."""

MARKER = "[[LOCKED]]"
SLOT_LINE = re.compile(
    r"\s*(?:(?:[-*•]|\d{1,2}[.)])\s+)?"
    r"(?:(?:answer|final answer|result|question|clarification|答案|最终答案|结果|问题)\s*[:：]\s*)?"
    r"\[\[LOCKED\]\][.!?。！？]?\s*", re.IGNORECASE)


def _request(agent, system, messages, validate):
    """Only carry a valid structured result into the next phase."""
    request = agent.truncate_messages([{"role": "system", "content": system}] + messages)
    if len(request) < 2:
        return None
    for _ in range(agent.num_retries):
        response = agent.completion(request)
        try:
            data = json.loads(response)
            if isinstance(data, dict) and validate(data):
                return data
        except (ValueError, TypeError):
            continue
    return None


def _valid_spans(view, turns, first_visible):
    spans = view.get("spans")
    if type(view.get("ready")) is not bool or not isinstance(spans, list):
        return False
    if view["ready"] and not spans:
        return False
    if not view["ready"] and not _nonempty(view.get("question")):
        return False
    return all(isinstance(s, dict) and type(s.get("turn")) is int
               and first_visible <= s["turn"] < len(turns) and _nonempty(s.get("text"))
               and s["text"] in turns[s["turn"]]["content"] for s in spans)


def _nonempty(value):
    return isinstance(value, str) and bool(value.strip())


def _validate_rewrite(data, locked):
    text = data.get("text")
    if data.get("locked") != locked or not isinstance(text, str) or text.count(MARKER) != 1:
        return False
    slot = next(line for line in text.splitlines() if MARKER in line)
    if not SLOT_LINE.fullmatch(slot):
        return False
    if locked in ("A", "B", "C", "D"):
        # Reject simple independent option claims in prose, even with a valid marker.
        claims = re.findall(r"(?:answer\s*(?:is|:)\s*(?:option\s+)?|"
                            r"correct\s+(?:answer|option|choice)\s*(?:is|:)\s*|"
                            r"答案[是为：:]\s*)\(?([A-D])\b", text, flags=re.I)
        if any(c.upper() != locked for c in claims):
            return False
        denied = re.findall(r"(?:answer\s+is\s+not\s+(?:option\s+)?|答案不是\s*)"
                            r"\(?([A-D])\b", text, flags=re.I)
        if locked in (c.upper() for c in denied):
            return False
    return True


def two_stage_response(agent, conversation):
    """Lock the answer within this turn. Each new user turn starts task analysis afresh."""
    turns = [{"role": m["role"], "content": m["content"]} for m in conversation]
    # Keep one user message for API role compatibility. Drop whole old turns if
    # needed: the baseline truncator otherwise drops the entire JSON transcript.
    indexed = [{"turn": i, **turn} for i, turn in enumerate(turns)]
    for first in range(len(turns)):
        transcript = [{"role": "user", "content": json.dumps(indexed[first:], ensure_ascii=False)}]
        if len(agent.truncate_messages([{"role": "system", "content": TASK_VIEW}] + transcript)) > 1:
            break
    else:
        return None
    view = _request(agent, TASK_VIEW, transcript, lambda d: _valid_spans(d, turns, first))
    if view is None:
        return None
    evidence = sorted(view["spans"], key=lambda s: (s["turn"], turns[s["turn"]]["content"].find(s["text"])))
    if view["ready"]:
        draft = _request(agent, SOLVE, [{"role": "user", "content":
            json.dumps([s["text"] for s in evidence], ensure_ascii=False)}],
            lambda d: d.get("kind") in ("answer", "clarify") and _nonempty(d.get("conclusion"))
            and isinstance(d.get("explanation"), str))
        if draft is None:
            return None
    else:
        draft = {"kind": "clarify", "conclusion": view["question"], "explanation": ""}

    locked = draft["conclusion"].strip()
    history = deepcopy(turns)
    if agent.with_proper_scaffolding:
        history = agent.add_scaffolding_to_conversation(history)
        if history is None:
            return None
    presentation_data = {"kind": draft["kind"], "locked": locked,
                         "explanation": draft["explanation"], "notes": agent.agent_notes}
    fixed_prompt = PRESENT + "\n" + json.dumps(presentation_data, ensure_ascii=False)
    rewrite = _request(agent, fixed_prompt, history, lambda d: _validate_rewrite(d, locked))
    if rewrite is None:
        response = "\n".join(filter(None, [draft["explanation"].strip(), locked]))
    else:
        response = rewrite["text"].replace(MARKER, locked)
    return {"response": response, "two_stage": {
        "kind": draft["kind"], "task_spans": evidence, "locked_answer": locked,
        "draft_explanation": draft["explanation"], "fallback_to_draft": rewrite is None,
    }}
