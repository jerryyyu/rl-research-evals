"""Codex CLI adapter for an externally isolated, time-limited evaluation."""

import json
import time
from pathlib import Path


def command(model, prompt, thread=None, effort="medium"):
    args = ["codex", "exec"]
    if thread:
        args.append("resume")
    else:
        args.append("--no-subagents")
    args.extend([
        "--json", "--ignore-user-config", "--ignore-rules",
        "--skip-git-repo-check", "--web-search", "disabled",
        "--dangerously-bypass-approvals-and-sandbox",
        "--model", model, "--effort", effort,
    ])
    for setting in (
        "mcp_servers={}", "analytics.enabled=false", "feedback.enabled=false",
        "check_for_update_on_startup=false", "features.plugins=false",
        "features.apps=false", "features.multi_agent=false",
        "features.multi_agent_v2=false",
    ):
        args.extend(["-c", setting])
    if thread:
        args.append(thread)
    return [*args, prompt]


def summary(log):
    """Count completed turns only. Cached input is a subset of input."""
    counts = dict(input_tokens=0, cached_input_tokens=0, output_tokens=0)
    thread = None
    turns = 0
    with Path(log).open(errors="replace") as stream:
        for line in stream:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if not isinstance(row, dict):
                continue
            if row.get("type") == "thread.started":
                thread = row["thread_id"]
            elif row.get("type") == "turn.completed" and row.get("usage"):
                turns += 1
                for key in counts:
                    counts[key] += row["usage"].get(key, 0)
    return thread, counts if turns else None


def run(boxed, work, env, log, model, hours, initial, followup, effort="medium"):
    """Call a trusted isolation runner with the remaining wall time, in seconds."""
    work, log = Path(work).resolve(), Path(log).resolve()
    if log.is_relative_to(work):
        raise ValueError("Keep logs outside the candidate tree")
    log.touch(exist_ok=False)
    start = time.monotonic()
    deadline = start + hours * 3600
    thread = None
    reason = "time up"
    short = 0
    while deadline - time.monotonic() > 30:
        began = time.monotonic()
        prompt = initial if thread is None else followup(deadline - began)
        args = command(model, prompt, thread, effort)
        with log.open("a") as stream:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            code = boxed(args, work, env, stream, remaining, gate=True)
        if code == "time up" or time.monotonic() >= deadline:
            break
        if (work / "CLAIM.json").is_file():
            reason = "submitted"
            break
        session, _ = summary(log)
        if not session or (thread and session != thread):
            reason = "missing or changed thread"
            break
        thread = session
        short = short + 1 if time.monotonic() - began < 60 else 0
        if short >= 5:
            reason = "repeated short turns"
            break
    return dict(model=model, effort=effort, ended=reason,
                seconds=time.monotonic() - start, usage=summary(log)[1])
