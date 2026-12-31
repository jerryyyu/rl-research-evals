"""Tell a Claude Code agent how many minutes it has left after every tool call.

    export EVAL_STARTED=$(date +%s); export EVAL_ENDS=$((EVAL_STARTED + 7200))
    claude -p "$TASK" --settings "$(python rleval/clock.py settings)" ...

`settings` prints a settings block that runs this file as a hook. The hook reads the two times from
the environment Claude Code was started with, which commands run by the agent cannot change. It states
the time and gives no advice, so every model gets the same information. Standard library only: copy
this file anywhere the agent can read but not write.
"""

from __future__ import annotations

import json
import os
import shlex
import sys
import time
from pathlib import Path

EVENTS = ("PostToolUse", "PostToolUseFailure")


def message(started: float, ends: float, now: float) -> str:
    left, total = max(0, int((ends - now) // 60)), round((ends - started) / 60)
    return f"Time check: {left} of {total} minutes left; cutoff at {time.strftime('%H:%M', time.localtime(ends))}."


def settings(python: str = sys.executable, script: str | Path = __file__) -> dict[str, object]:
    command = shlex.join([str(python), "-I", str(Path(script).resolve()), "hook"])
    hook = [{"hooks": [{"type": "command", "command": command, "timeout": 10}]}]
    return {"hooks": dict.fromkeys(EVENTS, hook)}


def hook(event: dict[str, str], now: float | None = None) -> dict[str, object]:
    text = message(
        float(os.environ["EVAL_STARTED"]), float(os.environ["EVAL_ENDS"]), time.time() if now is None else now
    )
    return {"hookSpecificOutput": {"hookEventName": event["hook_event_name"], "additionalContext": text}}


def main() -> None:
    if sys.argv[1:] == ["settings"]:
        print(json.dumps(settings()))
    elif sys.argv[1:] == ["hook"]:
        print(json.dumps(hook(json.load(sys.stdin))))
    else:
        raise SystemExit("usage: clock.py settings|hook")


if __name__ == "__main__":
    main()
