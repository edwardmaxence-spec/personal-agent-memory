"""Separate solving from preference-guided presentation for one public turn.

v2 changes (see 版本说明-v2.md):
- SOLVE writes unrestricted reasoning before committing to a conclusion.
- PRESENT returns plain reply text with a [[LOCKED]] placeholder instead of JSON.
- A presentation that disputes the locked conclusion triggers one re-solve.
- Repeated presentation failure falls back to the baseline single-call reply.
"""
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
Work it out step by step BEFORE committing to a conclusion: restate each condition
of the problem, then derive the result. For a multiple-choice question, test every
option against every condition and state explicitly why each failing option fails.
Length and format are unrestricted here; only you read "reasoning". Respect
constraints on the problem itself. If the reasoning reveals an error, correct it
before concluding. If insufficient information remains, ask a clarifying question
instead of guessing. Return one JSON object with the keys in exactly this order:
{"reasoning":"your full working","kind":"answer","conclusion":"the exact final answer",
"explanation":"a short justification consistent with the reasoning"}
or {"reasoning":"...","kind":"clarify","conclusion":"the specific question","explanation":""}.
For questions asking for one letter A through D, put only that letter in conclusion."""

RECHECK = """A reviewer doubts the conclusion above. Their note: {reason}
Re-derive the answer from the excerpts alone, testing every option against every
condition independently. Keep the conclusion if it survives; change it if it does not.
Return the same JSON format, reasoning first."""

PRESENT = """Rewrite the supplied draft as your reply to the user, in the user's preferred
style and language. Use relevant presentation preferences from the conversation and the
notes. Preserve the facts, inference and conclusion of the draft. Do not solve the task
again and never replace a clarifying question with a guess.
Write the conclusion (or the clarifying question) ONLY as the placeholder [[LOCKED]],
exactly once, on its own line. That line may contain only an optional bullet, an optional
label such as Answer:, Result: or Question:, the placeholder, and terminal punctuation; the
system inserts the locked text there. Put greetings and explanations on other lines and
never state an alternative conclusion.
If you are confident the draft's conclusion is wrong, do not write a reply. Output instead
a first line [[RECHECK]] followed by one sentence naming the violated condition.
Otherwise output only the reply text itself: no JSON, no code fences, no comments about
the rewrite."""

FORMAT_FEEDBACK = ("[Format check failed: {reason}. Rewrite the reply following the "
                   "system instructions. Output only the reply text.]")

MARKER = "[[LOCKED]]"
RECHECK_MARKER = "[[RECHECK]]"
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


def _valid_draft(data):
    return (isinstance(data.get("reasoning"), str) and data.get("kind") in ("answer", "clarify")
            and _nonempty(data.get("conclusion")) and isinstance(data.get("explanation"), str))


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


def check_rewrite(text, locked):
    """Return (status, reason). status is ok, format, or conflict."""
    if text is None or not text.strip():
        return "format", "empty reply"
    if text.lstrip().startswith(RECHECK_MARKER):
        return "conflict", text.lstrip()[len(RECHECK_MARKER):].strip() or "presenter requested recheck"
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


def _solve(agent, excerpts, previous=None, reason=None):
    messages = [{"role": "user", "content": json.dumps(excerpts, ensure_ascii=False)}]
    if previous is not None:
        messages += [{"role": "assistant", "content": json.dumps(previous, ensure_ascii=False)},
                     {"role": "user", "content": RECHECK.format(reason=reason)}]
    return _request(agent, SOLVE, messages, _valid_draft)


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
    excerpts = [s["text"] for s in evidence]
    if view["ready"]:
        draft = _solve(agent, excerpts)
        if draft is None:
            return None
    else:
        draft = {"reasoning": "", "kind": "clarify", "conclusion": view["question"], "explanation": ""}

    initial_locked = locked = draft["conclusion"].strip()
    history = deepcopy(turns)
    if agent.with_proper_scaffolding:
        history = agent.add_scaffolding_to_conversation(history)
        if history is None:
            return None

    attempts, recheck, response = [], None, None
    feedback = []
    while len(attempts) < MAX_PRESENT_CALLS:
        presentation_data = {"kind": draft["kind"], "locked": locked,
                             "explanation": draft["explanation"], "notes": agent.agent_notes}
        system = PRESENT + "\n" + json.dumps(presentation_data, ensure_ascii=False)
        request = agent.truncate_messages([{"role": "system", "content": system}] + history + feedback)
        if len(request) < 2:
            break
        raw = agent.completion(request)
        text = _plain(raw)
        status, reason = check_rewrite(text, locked)
        attempts.append({"status": status, "reason": reason, "locked": locked})
        if status == "ok":
            response = text.replace(MARKER, locked)
            break
        if status == "conflict" and recheck is None and draft["kind"] == "answer":
            revised = _solve(agent, excerpts, previous=draft, reason=reason)
            recheck = {"reason": reason, "before": locked,
                       "after": revised["conclusion"].strip() if revised else None}
            if revised is not None and revised["kind"] == "answer":
                draft = revised
                locked = revised["conclusion"].strip()
            feedback = []
            continue
        if status == "format":
            feedback = [{"role": "assistant", "content": raw if isinstance(raw, str) else ""},
                        {"role": "user", "content": FORMAT_FEEDBACK.format(reason=reason)}]
        else:
            # A second dispute after the one permitted re-solve: stop rewriting.
            break

    fallback = None
    if response is None:
        baseline = agent.baseline_response(conversation)
        if baseline is None:
            return None
        response = str(baseline["response"])
        fallback = "baseline"
    return {"response": response, "two_stage": {
        "kind": draft["kind"], "task_spans": evidence, "initial_locked": initial_locked,
        "locked_answer": None if fallback else locked, "solve_reasoning": draft["reasoning"],
        "draft_explanation": draft["explanation"], "presentation_attempts": attempts,
        "recheck": recheck, "fallback": fallback,
        "fallback_conflicts_lock": bool(fallback and conflict(response, locked)),
    }}
