"""Identify correction windows inside one completed MultiSessionCollab session."""

import re


_ACKNOWLEDGMENT = re.compile(
    r"\b(that(?:'s| is) (?:better|perfect|exactly|what I (?:wanted|asked))|"
    r"(?:yes|great|perfect)[,! .]+(?:thanks|thank you)|"
    r"(?:thanks|thank you) for (?:switching|changing|adjusting|using|keeping|formatting)|"
    r"this (?:format|style|version) (?:works|is better))\b", re.IGNORECASE
)


def _flag(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.lower() in {"true", "false"}:
        return value.lower() == "true"
    return None


def _acceptance_signal(correction, followup, feedback):
    if _flag(followup.get("enforce_preferences")) is not False:
        return None
    if _ACKNOWLEDGMENT.search(feedback):
        return "explicit_acknowledgment"
    before = correction.get("draft_answer")
    after = followup.get("draft_answer")
    if isinstance(before, str) and isinstance(after, str) and after.strip() and before.strip() != after.strip():
        return "draft_changed"
    return None


def correction_pairs(conversation, full_log):
    """Return candidate pairs, with zero-based indices into the public conversation.

    The generator prepends a fixed assistant greeting which is absent from full_log.
    Never match a rejection to this greeting, or link separate tasks. Unchanged drafts,
    silence, or termination alone do not establish acceptance. A changed draft is a
    behavioral proxy under the benchmark's draft protocol; only the signal escapes.
    """
    if not full_log:
        return []
    if len(conversation) != len(full_log) + 1:
        raise ValueError("Public conversation and simulator events have different lengths")
    for turn, event in zip(conversation[1:], full_log):
        if turn["content"] != str(event["response"]):
            raise ValueError("Simulator events do not match the public conversation")

    pairs = []
    for start in range(1, len(conversation) - 3):
        window = conversation[start:start + 4]
        if [turn["role"] for turn in window] != ["assistant", "user", "assistant", "user"]:
            continue
        correction, followup = full_log[start], full_log[start + 2]
        if _flag(correction.get("enforce_preferences")) is not True:
            continue
        negative, request, positive, feedback = [turn["content"] for turn in window]
        if not all(text.strip() for text in (negative, request, positive, feedback)) or negative.strip() == positive.strip():
            continue
        signal = _acceptance_signal(correction, followup, feedback)
        if signal:
            pairs.append({
                "negative": negative, "correction": request, "positive": positive,
                "feedback": feedback, "acceptance_signal": signal,
                "turns": dict(zip(("negative", "correction", "positive", "feedback"), range(start, start + 4))),
            })
    return pairs
