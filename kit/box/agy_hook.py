"""What Antigravity runs before each model call and before each tool call. box.py puts this next to clock.py.

Before a model call it states the time, in the same words the other agents get after every command. Before a tool call it
refuses what the others don't have either: web search (Google runs it, so the sealed network would not stop it), subagents,
browsers and plugins.
"""

import importlib
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

ALLOWED = {
    "read_file",
    "write_file",
    "edit_file",
    "run_command",
    "manage_task",
    "schedule",
    "update_steps",  # what it is offered
    "view_file",
    "write_to_file",
    "replace_file_content",
    "multi_replace_file_content",
    "command_status",
    "send_command_input",
    "grep_search",
    "find_by_name",
    "list_dir",
    "finish",
}  # older names for the same things


def answer(event: dict[str, Any], now: float | None = None) -> dict[str, Any]:
    if event["hookEventName"] == "PreToolUse":
        if event["toolCall"]["name"] in ALLOWED:
            return {}
        return {"decision": "deny", "reason": "This tool is turned off here. Use the file tools and shell commands."}
    if event.get("invocationNum", 0) == 0:  # nothing has been run yet, and the prompt has just given the time
        return {}
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    message = importlib.import_module("clock").message  # it is not in this folder but in the agent's copy of it

    text = message(
        float(os.environ["EVAL_STARTED"]), float(os.environ["EVAL_ENDS"]), time.time() if now is None else now
    )
    return {"injectSteps": [{"systemMessage": {"systemMessage": text}}]}


if __name__ == "__main__":
    print(json.dumps(answer(json.load(sys.stdin))))
