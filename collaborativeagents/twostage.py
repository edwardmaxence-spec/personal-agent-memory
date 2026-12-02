"""Separate solving from preference-guided presentation for one public turn.

v2 changes (see 版本说明-v2.md):
- SOLVE writes unrestricted plain-text reasoning, then ends with one JSON line holding the
  conclusion (2026-12-02: long reasoning inside a JSON string was the main format failure).
- Task view and solve get up to 3 attempts with the specific format problem as feedback;
  if all fail the session fails visibly (StructuredOutputError), never another method.
- PRESENT returns plain reply text with a [[LOCKED]] placeholder instead of JSON.
- The locked conclusion never changes after solving (paper: rewrite without altering the answer).
  A presentation that contradicts it is rejected and rewritten; the presenter's doubt is logged.
- Repeated presentation failure sends the locked conclusion with the solve explanation.
"""
from copy import deepcopy
import json
import re

from .structured import StructuredOutputError, ask, parse_json_object


TASK_VIEW = """Prepare a task-only view of the public conversation. Decide whether
the assistant has enough information to answer the current substantive question.
Copy the necessary question, choices, conditions, and requested substantive method
(e.g. a proof by induction) as VERBATIM spans. Include the latest substantive
correction. For a turn that asks only for a different presentation of the previous
answer, retain the underlying task. Omit social exchanges and constraints on tone,
length, number of displayed steps, and formatting. Separate a task and a formatting
request in the same sentence by copying just the task clause. Use earlier
assistant text only if needed to resolve what the user refers to. Do not solve.
Track the active task across the WHOLE visible conversation, not just the latest user
message. Conditions and choices may arrive in separate earlier messages: combine their
verbatim spans and retain them until the user actually replaces or corrects the task.
A thank-you, confirmation (e.g. "Option C it is"), request to continue, or format-only
correction does NOT erase the active task or make previously supplied information missing.
If the earlier task is complete, keep ready=true with its original conditions and choices;
do not ask the user to repeat them. Do not copy a previous answer as a substitute for the
original task, and do not treat acceptance as evidence that an answer is correct.
Still use ready=false when an essential condition or set of choices really is absent.
This extracts task context only: do not cache or lock any answer across turns.
Return JSON {"spans":[{"turn":0,"text":"exact excerpt"}],"ready":true} or,
if the information is insufficient, set ready to false and include a nonempty
"question" asking for the missing fact. Turn indices are zero-based."""

SOLVE = """Solve the task using the public excerpts, listed in conversational order.
First write your full working as plain text (not JSON), BEFORE committing to a conclusion:
restate each condition of the problem, then derive the result. For a multiple-choice
question, test every option against every condition and state explicitly why each failing
option fails. The working has no user-facing style restrictions; only you read it. The API output
limit is finite: complete the reasoning and reserve room for the final JSON line. Respect
constraints on the problem itself. If the working reveals an error, correct it before
concluding. If insufficient information remains, ask a clarifying question instead of guessing.
After the working, end with exactly one final line containing only a JSON object:
{"kind":"answer","conclusion":"the exact final answer","explanation":"a short justification consistent with the working"}
or {"kind":"clarify","conclusion":"the specific question","explanation":""}.
Write nothing after that line. For questions asking for one letter A through D, put only
that letter in conclusion."""

PRESENT = """Rewrite the supplied draft as your reply to the user, in the user's preferred
style and language. Use relevant presentation preferences from the conversation and the
notes. Preserve the facts, inference and conclusion of the draft. Do not solve the task
again and never replace a clarifying question with a guess.
Write the conclusion (or the clarifying question) ONLY as the placeholder [[LOCKED]],
exactly once, on its own line. That line may contain only an optional bullet, an optional
label such as Answer:, Result: or Question:, the placeholder, and terminal punctuation; the
system inserts the locked text there. Put greetings and explanations on other lines and
never state an alternative conclusion.
The conclusion is final and will not change. If you believe it is wrong, you may put one
first line [[DISPUTE]] followed by one sentence naming the violated condition; that line is
logged for analysis and removed before sending. The rest must still be a reply that presents
the locked conclusion consistently. Output only the reply text itself: no JSON, no code
fences, no comments about the rewrite."""

FORMAT_FEEDBACK = ("[Format check failed: {reason}. Rewrite the reply following the "
                   "system instructions. Output only the reply text.]")
CONFLICT_FEEDBACK = ("[Consistency check failed: {reason}. The conclusion in [[LOCKED]] is final. "
                     "Rewrite the reply so that nothing in it states or implies a different "
                     "conclusion. Output only the reply text.]")

FENCE = "\x60"
MARKER = "[[LOCKED]]"
DISPUTE_MARKER = "[[DISPUTE]]"
# Internal reasoning needs more headroom than a user-facing reply. This remains a
# finite limit, not a guarantee of unbounded reasoning. Other calls keep 2048 tokens.
SOLVE_MAX_TOKENS = 8192
MAX_PRESENT_CALLS = 3
SLOT_LINE = re.compile(
    r"\s*(?:(?:[-*•]|\d{1,2}[.)])\s+)?"
    r"(?:(?:answer|final answer|result|question|clarification|答案|最终答案|结果|问题)\s*[:：]\s*)?"
    r"\[\[LOCKED\]\][.!?。！？]?\s*", re.IGNORECASE)

# Option letters are matched case-sensitively: "a" is an English article.
_REF = r"(?:\(\s*{L}\s*\)|(?i:option|choice)\s+\(?{L}\b\)?)"
_DENIAL = re.compile(r"(?i:does not|doesn't|do not|cannot|can't|fails?|violates?|is not|isn't|"
                     r"is invalid|is wrong|is incorrect|is impossible|not satisf\w*)")
_AFFIRM = [
    r"(?i:answer|correct (?:answer|option|choice))\s*(?i:is|:)\s*(?i:option\s+)?\(?([A-D])\b",
    r"答案[是为：:]\s*\(?([A-D])\b",
    r"\(([A-D])\)[^.\n]{0,40}?\b(?i:is the (?:only )?(?:correct|valid|consistent|right) "
    r"(?:answer|option|choice))",
]


def _ask(agent, stage, system, messages, parse):
    return ask(agent.completion, agent.truncate_messages, stage, system, messages, parse)


def _parse_view(raw, turns, first_visible):
    """Task view: every span must be a verbatim excerpt of a visible turn."""
    view, reason = parse_json_object(raw)
    if reason:
        return None, reason
    spans = view.get("spans")
    if type(view.get("ready")) is not bool or not isinstance(spans, list):
        return None, 'need a boolean "ready" and a "spans" array'
    if view["ready"] and not spans:
        return None, '"ready" is true but no spans were copied'
    if not view["ready"] and not _nonempty(view.get("question")):
        return None, '"ready" is false but "question" is empty'
    for span in spans:
        if not (isinstance(span, dict) and type(span.get("turn")) is int and _nonempty(span.get("text"))):
            return None, 'each span needs an integer "turn" and a nonempty "text"'
        if not first_visible <= span["turn"] < len(turns):
            return None, f"span turn {span['turn']} is outside the visible conversation"
        if span["text"] not in turns[span["turn"]]["content"]:
            return None, f"span text is not a verbatim excerpt of turn {span['turn']}"
    return view, None


def _final_json(text):
    """Split 'working ... {final JSON}' into (working, object); None if no trailing object."""
    decoder = json.JSONDecoder(strict=False)
    position = text.rfind("{")
    while position != -1:
        try:
            data, end = decoder.raw_decode(text, position)
        except ValueError:
            data = None
        if isinstance(data, dict) and not text[end:].strip().strip(FENCE).strip():
            working = text[:position].rstrip()
            if working.endswith(FENCE * 3 + "json"):
                working = working[:-4]
            return working.rstrip().rstrip(FENCE).rstrip(), data
        position = text.rfind("{", 0, position)
    return None


def parse_solve(raw):
    """Solve: plain-text working followed by one final JSON line. Returns (draft, reason)."""
    if not isinstance(raw, str) or not raw.strip():
        return None, "empty reply"
    split = _final_json(raw.strip())
    if split is None:
        return None, "the reply must end with one JSON object on its own final line"
    working, data = split
    if not working and isinstance(data.get("reasoning"), str):
        working = data["reasoning"]  # tolerated legacy layout: reasoning inside the JSON
    if data.get("kind") not in ("answer", "clarify"):
        return None, '"kind" must be "answer" or "clarify"'
    if not _nonempty(data.get("conclusion")) or not isinstance(data.get("explanation"), str):
        return None, 'need a nonempty "conclusion" and a string "explanation"'
    if data["kind"] == "answer" and not working.strip():
        return None, "write the full working as plain text before the final JSON line"
    return {"reasoning": working, "kind": data["kind"], "conclusion": data["conclusion"],
            "explanation": data["explanation"]}, None


def _nonempty(value):
    return isinstance(value, str) and bool(value.strip())


def conflict(text, locked):
    """Return a reason if prose disputes a locked option letter, else None."""
    if locked not in ("A", "B", "C", "D"):
        return None
    clean = re.sub(r"\*\*|__|`", "", text)
    for pattern in _AFFIRM:
        others = [c for c in re.findall(pattern, clean) if c != locked]
        if others:
            return f"prose affirms option {others[0]}"
    ref = _REF.format(L=locked)
    for match in re.finditer(ref, clean):
        clause = re.split(r"[.;:\n]", clean[match.end():match.end() + 60], maxsplit=1)[0]
        if _DENIAL.search(clause):
            return f"prose denies locked option {locked}"
    return None


def _plain(response):
    """Accept plain text; tolerate a fenced block or a legacy {"text": ...} object."""
    if not isinstance(response, str):
        return None
    text = response.strip()
    fenced = re.fullmatch(r"```[\w-]*\n(.*?)\n```", text, flags=re.S)
    if fenced:
        text = fenced.group(1).strip()
    if text.startswith("{"):
        try:
            data = json.loads(text)
        except ValueError:
            return text
        if isinstance(data, dict) and isinstance(data.get("text"), str):
            return data["text"]
    return text


def split_dispute(text):
    """Separate an optional leading [[DISPUTE]] line (logged, never sent) from the reply."""
    if text is None:
        return None, None
    stripped = text.lstrip()
    if not stripped.startswith(DISPUTE_MARKER):
        return None, text
    first, _, rest = stripped.partition("\n")
    return first[len(DISPUTE_MARKER):].strip() or "presenter disputed without reason", rest.strip()


def check_rewrite(text, locked):
    """Return (status, reason). status is ok, format, or conflict."""
    if text is None or not text.strip():
        return "format", "empty reply"
    if text.count(MARKER) != 1:
        return "format", f"the placeholder {MARKER} must appear exactly once, found {text.count(MARKER)}"
    slot = next(line for line in text.splitlines() if MARKER in line)
    if not SLOT_LINE.fullmatch(re.sub(r"\*\*|__", "", slot)):
        return "format", (f"the line containing {MARKER} may hold only a bullet, a label and "
                          "punctuation; move other words to a separate line")
    reason = conflict(text.replace(MARKER, locked), locked)
    if reason:
        return "conflict", reason
    return "ok", ""


def _solve(agent, excerpts):
    messages = [{"role": "user", "content": json.dumps(excerpts, ensure_ascii=False)}]
    # Reserve the SAME output budget when truncating input and making the API call.
    # Keep both overrides local: baseline, memory and presentation defaults are unchanged.
    return ask(lambda request: agent.completion(request, max_tokens=SOLVE_MAX_TOKENS),
               lambda request: agent.truncate_messages(request, max_new_tokens=SOLVE_MAX_TOKENS),
               "solve", SOLVE, messages, parse_solve)


def two_stage_response(agent, conversation):
    """Lock the answer within this turn. Each new user turn starts task analysis afresh.

    Raises StructuredOutputError when the task view or solve step yields no usable output.
    """
    turns = [{"role": m["role"], "content": m["content"]} for m in conversation]
    # Keep one user message for API role compatibility. Drop whole old turns if
    # needed: the baseline truncator otherwise drops the entire JSON transcript.
    indexed = [{"turn": i, **turn} for i, turn in enumerate(turns)]
    for first in range(len(turns)):
        transcript = [{"role": "user", "content": json.dumps(indexed[first:], ensure_ascii=False)}]
        if len(agent.truncate_messages([{"role": "system", "content": TASK_VIEW}] + transcript)) > 1:
            break
    else:
        raise StructuredOutputError("task_view", [{"status": "input_too_long"}])
    view, view_attempts = _ask(agent, "task_view", TASK_VIEW, transcript,
                               lambda raw: _parse_view(raw, turns, first))
    solve_attempts = []
    evidence = sorted(view["spans"], key=lambda s: (s["turn"], turns[s["turn"]]["content"].find(s["text"])))
    excerpts = [s["text"] for s in evidence]
    if view["ready"]:
        draft, solve_attempts = _solve(agent, excerpts)
    else:
        draft = {"reasoning": "", "kind": "clarify", "conclusion": view["question"], "explanation": ""}

    locked = draft["conclusion"].strip()
    history = deepcopy(turns)
    if agent.with_proper_scaffolding:
        history = agent.add_scaffolding_to_conversation(history)
        if history is None:
            return None

    # The lock is final: every attempt presents the same conclusion. A conflicting or
    # malformed rewrite is rejected and retried with the specific reason as feedback.
    presentation_data = {"kind": draft["kind"], "locked": locked,
                         "explanation": draft["explanation"], "notes": agent.agent_notes}
    system = PRESENT + "\n" + json.dumps(presentation_data, ensure_ascii=False)
    attempts, disputes, response, feedback = [], [], None, []
    while len(attempts) < MAX_PRESENT_CALLS:
        request = agent.truncate_messages([{"role": "system", "content": system}] + history + feedback)
        if len(request) < 2:
            break
        raw = agent.completion(request)
        dispute, text = split_dispute(_plain(raw))
        if dispute:
            disputes.append({"attempt": len(attempts), "reason": dispute})
        status, reason = check_rewrite(text, locked)
        attempts.append({"status": status, "reason": reason})
        if status == "ok":
            response = text.replace(MARKER, locked)
            break
        template = FORMAT_FEEDBACK if status == "format" else CONFLICT_FEEDBACK
        feedback = [{"role": "assistant", "content": raw if isinstance(raw, str) else ""},
                    {"role": "user", "content": template.format(reason=reason)}]

    fallback = None
    if response is None:
        # Stay inside the mechanism: send the solve stage's own output with the locked line.
        response = "\n".join(filter(None, [draft["explanation"].strip(), locked]))
        fallback = "draft"
    return {"response": response, "two_stage": {
        "kind": draft["kind"], "task_spans": evidence, "locked_answer": locked,
        "task_view_attempts": view_attempts, "solve_attempts": solve_attempts,
        "solve_reasoning": draft["reasoning"], "draft_explanation": draft["explanation"],
        "solve_max_tokens": SOLVE_MAX_TOKENS if view["ready"] else None,
        "presentation_attempts": attempts, "presenter_disputes": disputes, "fallback": fallback,
        "fallback_conflicts_lock": bool(fallback and conflict(response, locked)),
    }}
