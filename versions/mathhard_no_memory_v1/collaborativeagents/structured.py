"""Structured-output requests shared by the mechanism steps.

A model step whose output the code must read (task view, solve, feedback annotation, contrast
inference) gets up to MAX_ATTEMPTS calls. After a malformed reply the same step is asked again
with the specific problem appended to its instructions. The step, its inputs and its role in
the mechanism never change; if every attempt fails, StructuredOutputError is raised and the
session fails visibly (decision 2026-12-02: no silent substitution by another method).
"""

import json


MAX_ATTEMPTS = 3

RETRY_NOTE = ("\n\n[Your previous output could not be used: {reason}. "
              "Produce the output again, following the required format exactly.]")


class StructuredOutputError(RuntimeError):
    """A mechanism step produced no usable output within MAX_ATTEMPTS calls."""

    def __init__(self, stage, attempts):
        super().__init__(f"{stage}: no usable output after {len(attempts)} attempts")
        self.stage = stage
        self.attempts = attempts


def parse_json_object(raw):
    """Parse a reply that must be one JSON object. Returns (data, reason)."""
    if not isinstance(raw, str):
        return None, "empty reply"
    text = raw.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
    try:
        data = json.loads(text, strict=False)
    except ValueError as error:
        return None, f"not a single valid JSON object ({error.msg})"
    if not isinstance(data, dict):
        return None, "the JSON value must be an object"
    return data, None


def ask(complete, truncate, stage, system, messages, parse, max_attempts=MAX_ATTEMPTS):
    """Call one mechanism step until parse(raw) succeeds. Returns (data, attempts).

    parse returns (data, None) on success or (None, reason). The reason is shown to the model
    on the next attempt and kept in the attempt log.
    """
    attempts = []
    instruction = system
    for _ in range(max_attempts):
        request = truncate([{"role": "system", "content": instruction}] + messages)
        if len(request) < 2:
            attempts.append({"status": "input_too_long"})
            break
        raw = complete(request)
        data, reason = parse(raw)
        if reason is None:
            attempts.append({"status": "ok"})
            return data, attempts
        attempts.append({"status": "invalid", "reason": reason})
        instruction = system + RETRY_NOTE.format(reason=reason)
    raise StructuredOutputError(stage, attempts)
