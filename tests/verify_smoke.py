"""Verify a worktree's real smoke entry with synthetic tasks, transport and temporary output."""

import argparse
import contextlib
from hashlib import sha256
from itertools import combinations
import io
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch


QUESTION = "For the first question, choose B."
NEXT_QUESTION = "For the second question, choose B."
PREFERENCE = "When comparing options, I like bullets."
RULE = "When comparing options, use bullets."
NOTE = "Synthetic baseline memory."


def block_network(event, args):
    if event in {"socket.connect", "socket.getaddrinfo", "socket.sendto", "socket.sendmsg"}:
        raise AssertionError(f"Forbidden network operation during offline verification: {event}")


def canned_reply(messages, steps):
    first = messages[0]["content"]
    last = messages[-1]["content"]
    if first.startswith("You are a user simulator"):
        phase = (len(messages) - 2) // 2
        is_first = QUESTION in first
        correction = is_first and phase == 1
        done = phase >= (2 if is_first else 1)
        reply = "TERMINATE" if done else PREFERENCE if correction else QUESTION if is_first else NEXT_QUESTION
        body = {"reasoning": "fixture", "draft_answer": "B" if done else "unknown",
                "should_terminate": done, "response": reply, "enforce_preferences": correction}
        tag = "user"
    elif first.startswith("You are an expert evaluator"):
        body, tag = {"reasoning": "fixture", "accuracy": 1}, "judge"
    elif first.startswith("You are a collaborative AI agent learning"):
        body, tag = NOTE, "original_update"
    elif first.startswith("You are a preprocessing agent"):
        body, tag = {"reasoning": "fixture", "relevant_notes": ""}, "retrieve"
    elif first.startswith("Annotate the user's feedback"):
        turns = json.loads(last)
        items = []
        for t in turns:
            if t["role"] != "user":
                continue
            fix = t["content"] == PREFERENCE
            items.append({"turn": t["turn"], "communication_correction": fix,
                          "correction_quote": t["content"] if fix else "", "task_dispute": False,
                          "reaction": "none" if t["turn"] == 1 else "proceeds", "approval_quote": "",
                          "preference_statements": [{"quote": t["content"]}] if fix else []})
        body, tag = {"annotations": items}, "annotate"
    elif first.startswith("Examine the labeled windows"):
        body = {"findings": [{"pair_index": 0, "scope": "Comparing options", "rule": RULE,
                              "persistence": "cross_task", "evidence": PREFERENCE}]}
        tag = "contrast"
    elif first.startswith("Use the observed correction"):
        data = json.loads(last)
        pair = data["pair"]
        body = {"proposals": [{"target": None, "rule": RULE, "negative_excerpt": pair["negative"],
                               "positive_excerpt": pair["positive"], "scope": "Comparing options",
                               "basis": 0 if data["scope_basis"] is not None else None}]}
        tag = "boundary_propose"
    elif first.startswith("Independently test"):
        historical = json.loads(last)["historical_positives"]
        body = {"supported": True, "excludes_negative": True, "allows_positive": True,
                "scope_within_basis": True if json.loads(last)["scope_basis"] is not None else None,
                "historical": [{"id": x["id"], "compatible": True} for x in historical],
                "historical_negative": [{"id": x["id"], "still_excluded": True}
                                        for x in json.loads(last)["historical_negatives"]]}
        tag = "boundary_verify"
    elif first.startswith("Prepare a task-only view"):
        turns = [json.loads(m["content"]) for m in messages[1:]]
        if len(turns) == 1 and isinstance(turns[0], list):
            turns = turns[0]
        task = next(t for t in turns if t["content"] in (QUESTION, NEXT_QUESTION))
        body = {"ready": True, "spans": [{"turn": task["turn"], "text": task["content"]}]}
        tag = "task_view"
    elif first.startswith("Solve the task using"):
        assert PREFERENCE not in last and RULE not in last and NOTE not in last
        body, tag = {"reasoning": "fixture", "kind": "answer", "conclusion": "B", "explanation": "fixture"}, "solve"
    elif first.startswith("Rewrite the supplied draft"):
        body = "- [[LOCKED]]" if PREFERENCE == last else "[[LOCKED]]"
        tag = "present"
    elif first.startswith(("You are an AI agent helping users", "You are a collaborative AI agent helping users")):
        body, tag = ("- B" if PREFERENCE == last else "B"), "original_answer"
    else:
        raise AssertionError("Unexpected prompt prefix: " + first[:110])
    steps.append(tag)
    return body if isinstance(body, str) else json.dumps(body)


def verify(smoke, flags, source="public"):
    steps = []
    request_log = []

    def create(**kwargs):
        assert kwargs["model"] == "deepseek-flash" and kwargs["extra_body"]["thinking"]["type"] == "disabled"
        request_log.append(kwargs)
        content = canned_reply(kwargs["messages"], steps)
        choice = SimpleNamespace(message=SimpleNamespace(content=content), finish_reason="stop")
        return SimpleNamespace(choices=[choice], usage=None, model="deepseek-flash")

    fake_openai = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    args = [str(smoke.__file__)] + [arg for f in flags for arg in ("--mechanism", f)] + ["--evidence-source", source]
    problems = [{"problem": p, "solution": "B"} for p in (QUESTION, NEXT_QUESTION)]
    profile = {"i": 0, "persona": "a synthetic learner", "preferences": [PREFERENCE, "concise", "polite"]}
    with tempfile.TemporaryDirectory() as name, contextlib.ExitStack() as stack:
        stack.enter_context(patch.object(smoke, "ROOT", Path(name)))
        stack.enter_context(patch.object(smoke, "load_dotenv", return_value=False))
        stack.enter_context(patch.dict(os.environ, {"DEEPSEEK_API_BASE": "https://api.deepseek.com/v1",
                "DEEPSEEK_API_KEY": "offline-placeholder", "DEEPSEEK_MODEL": "deepseek-flash"}))
        stack.enter_context(patch.object(smoke, "OpenAI", return_value=fake_openai))
        stack.enter_context(patch.object(smoke.collaborator_module, "token_counter", return_value=100))
        stack.enter_context(patch.object(smoke.run, "load_dataset", return_value=(problems, "Solve the task.")))
        stack.enter_context(patch.object(smoke.run, "load_user_profiles", return_value=[profile]))
        stack.enter_context(patch.object(smoke.subprocess, "check_output", return_value="offline-test"))
        stack.enter_context(patch.object(sys, "argv", args))
        with contextlib.redirect_stdout(io.StringIO()):
            smoke.main()
        folder, = (Path(name) / "outputs").iterdir()
        summary = json.loads((folder / "summary.json").read_text(encoding="utf-8"))
        config = json.loads((folder / "config.json").read_text(encoding="utf-8"))
        assert set(config.get("mechanisms", [])) == set(flags)
        assert config.get("evidence_source") == source
        result = json.loads((folder / "results.json").read_text(encoding="utf-8"))
    assert summary["status"] == "complete" and summary["completed_sessions"] == 2
    assert summary["api_calls"] == len(steps) and summary["average_user_effort"] == .5
    first_session, next_session = result["sessions"]
    assert first_session["agent_notes"]["agent_notes"] == next_session["notes_before"] != ""
    for mechanism, tag in dict(contrast="contrast", boundary="boundary_verify", twostage="solve").items():
        assert (tag in steps) == (mechanism in flags), (tag, flags, steps)
    assert ("original_update" in steps) == (not set(flags).intersection({"contrast","boundary"}))
    learns = bool(set(flags).intersection({"contrast", "boundary"}))
    assert ("annotate" in steps) == (learns and source == "public"), (flags, source, steps)
    for session in result["sessions"]:
        assert session["evaluation"]["accuracy"]["accuracy"] == 1
    if "contrast" in flags or "boundary" in flags:
        assert RULE in next_session["notes_before"]
        assert next_session["notes_before"] == next_session["agent_notes"]["agent_notes"]
    result["evaluation"]["evaluated_conversations"].sort(key=lambda s: s["session_index"])
    # Judge jobs can be scheduled in either order. Include their exact requests in a stable order.
    requests = [r for t, r in zip(steps, request_log) if t != "judge"]
    judges = [r for t, r in zip(steps, request_log) if t == "judge"]
    canonical = json.dumps([result, requests, sorted(judges, key=lambda r: str(r["messages"]))], sort_keys=True)
    return {"mechanisms": list(flags), "evidence_source": source, "fake_calls": len(steps), "sessions": 2,
            "trace_sha256": sha256(canonical.encode()).hexdigest()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("worktree", type=Path)
    parser.add_argument("--expected-off-hash")
    args = parser.parse_args()
    sys.addaudithook(block_network)
    os.environ.update(LITELLM_LOCAL_MODEL_COST_MAP="True", DO_NOT_TRACK="1", HF_HUB_OFFLINE="1",
                      TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1")
    tree = args.worktree.resolve()
    sys.path.insert(0, str(tree))
    import run_logiqa_smoke as smoke
    if (tree / "collaborativeagents/mechanisms.py").is_file():
        from collaborativeagents.mechanisms import AVAILABLE
    else:
        AVAILABLE = ()
    for size in range(len(AVAILABLE) + 1):
        for flags in combinations(AVAILABLE, size):
            sources = ("public", "oracle") if set(flags) & {"contrast", "boundary"} else ("public",)
            for source in sources:
                report = verify(smoke, flags, source)
                if not flags and args.expected_off_hash:
                    assert report["trace_sha256"] == args.expected_off_hash, report
                print(json.dumps(report), flush=True)


if __name__ == "__main__":
    main()
