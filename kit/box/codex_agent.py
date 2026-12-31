"""Run OpenAI's Codex CLI as the agent, in the same sealed box as Claude Code. box.py calls this for gpt- models.

The login lives in /root/codex, which only root can read. It is copied into a run's own home while the agent works,
and taken away before anything is graded. Like Claude's key, the agent itself could read it during the run.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from collections.abc import Callable, Iterable, Iterator
from contextlib import suppress
from pathlib import Path
from typing import Any

import logins
from logins import Tokens, fields, one_line, reclaim, rows, secrets, token_counts, whole_lines

scrub = logins.scrub

NAME, VERSION = "codex", "0.180.0"
LOGIN = Path("/root/codex/auth.json")
HOSTS = {"chatgpt": "chatgpt.com:443,auth.openai.com:443", "apikey": "api.openai.com:443"}
# Dollars per million tokens: input, cached input, output. Standard short-context API prices from
# https://developers.openai.com/api/docs/pricing/ on December 26, 2026. A request with more than LONG input tokens costs
# twice as much for input and 1.5 times for output. Cache writes cost more too, and are not counted.
RATES = {
    "gpt-6.3-astra": (8, 0.40, 40),
    "gpt-6.2-sol": (2, 0.10, 10),
    "gpt-6.1-terra": (1, 0.05, 5),
    "gpt-6-luna": (0.10, 0.01, 0.50),
}
FLAGS = (
    "--json",
    "--skip-git-repo-check",
    "--ignore-user-config",
    "--ignore-rules",
    "--dangerously-bypass-approvals-and-sandbox",  # the box is the sandbox
    "--dangerously-bypass-hook-trust",
)  # so the clock hook runs without someone approving it by hand
SETTINGS = (
    "mcp_servers={}",
    "analytics.enabled=false",
    "feedback.enabled=false",
    "check_for_update_on_startup=false",
    "features.plugins=false",
    "features.apps=false",
    'cli_auth_credentials_store="file"',
    "features.multi_agent=false",
    "features.multi_agent_v2=false",
)
LONG = 272_000
COUNTS: tuple[str, ...] = ("input_tokens", "cached_input_tokens", "output_tokens")


def mine(model: str) -> bool:
    return model.startswith("gpt-")


def check(model: str, effort: str) -> None:
    if model not in RATES:
        raise SystemExit(f"No price for {model!r}, so its cap could not be kept. Known: {', '.join(RATES)}")
    if effort == "max":
        raise SystemExit("Use low, medium, high or xhigh for a gpt- model.")
    if not LOGIN.is_file():
        raise SystemExit("Codex is not logged in on this machine. Run ./fly-e2e.sh login first.")


def install(sh: Callable[..., None]) -> None:
    sh(["npm", "install", "-g", "--silent", f"@openai/codex@{VERSION}"])
    for args in (["exec"], ["exec", "resume"]):
        text = subprocess.run(["codex", *args, "--help"], check=True, capture_output=True, text=True).stdout
        if missing := [f for f in (*FLAGS, "--effort", "--web-search", "--model") if f not in text]:
            raise RuntimeError(f"codex {' '.join(args)} has no {', '.join(missing)}")


def clock_setting(settings: str) -> str:
    """Claude's clock hook, in Codex's form. Codex's PostToolUse also runs after a command that failed."""
    command = json.loads(settings)["hooks"]["PostToolUse"][0]["hooks"][0]["command"]
    return f'hooks.PostToolUse=[{{hooks=[{{type="command",command={json.dumps(command)},timeout=10}}]}}]'


def command(
    model: str, effort: str, prompt: str, clock: str, thread: str | None = None, extra: Iterable[str] = ()
) -> list[str]:
    cmd = ["codex", "exec", *(["resume"] if thread else []), *FLAGS, "--web-search", "disabled"]
    cmd += ["--model", model, "--effort", effort]
    for setting in (*SETTINGS, clock_setting(clock), *extra):
        cmd += ["-c", setting]
    return cmd + ([thread, prompt] if thread else ["--no-subagents", prompt])


def kind() -> str:
    return "apikey" if json.loads(LOGIN.read_text()).get("OPENAI_API_KEY") else "chatgpt"


def hosts() -> str:
    return HOSTS[kind()]


def env() -> dict[str, str]:
    return {"CODEX_HOME": "/home/agent/.codex"}


def known() -> list[bytes]:
    return secrets(LOGIN.read_text())


def thread(log: Path) -> str | None:
    return next((r["thread_id"] for r in rows(log) if r.get("type") == "thread.started"), None)


def report(log: Path, model: str, effort: str) -> dict[str, object]:  # noqa: ARG001  agy_agent has something to say here
    return {}


class Meter:
    """The tokens and estimated cost of one run so far. It only goes up, even if the agent deletes Codex's session files.

    Codex adds its running totals to a session file after every model request. The step between two totals is one request,
    which is what decides between short and long prices. The log has a total only when a turn ends: it is the fallback.
    Totals count from the start of the conversation, also after a resume. Each file is read from where the last look ended."""

    def __init__(self, model: str, log: Path, home: Path) -> None:
        self.model, self.log, self.home = model, log, home
        self.seen: dict[Path, int] = {}
        self.threads: dict[str, Tokens] = {}
        self.turns, self.dollars = dict.fromkeys(COUNTS, 0), 0.0

    def new(self, path: Path) -> Iterator[Any]:
        """What the complete lines added since the last look say about tokens."""
        with suppress(OSError):  # moved while being read
            if path.is_symlink() or not path.is_file():
                return
            start = self.seen.get(path, 0)
            if path.stat().st_size < start:
                start = 0
            with open(path, "rb") as f:
                for line in whole_lines(f, start):
                    start += len(line)
                    if b"token_count" in line or b"turn.completed" in line:
                        with suppress(ValueError):
                            yield json.loads(line)
            self.seen[path] = start

    def look(self) -> Meter:
        for row in self.new(self.log):
            if total := counts(row, "turn.completed", "usage"):
                self.turns = {k: max(self.turns[k], total[k]) for k in COUNTS}
        for path in (self.home / "home/.codex/sessions").rglob("rollout-*.jsonl"):
            for row in self.new(path):
                if total := counts(fields(row).get("payload"), "token_count", "info", "total_token_usage"):
                    self.add(path.stem[-36:], total)  # the name ends with the thread's id
        return self

    def add(self, thread: str, total: Tokens) -> None:
        old = self.threads.setdefault(thread, dict.fromkeys(COUNTS, 0))
        step = {k: max(0, total[k] - old[k]) for k in COUNTS}
        self.dollars += price(self.model, step)
        old.update({k: old[k] + step[k] for k in COUNTS})

    def tokens(self) -> Tokens:
        live = {k: sum(t[k] for t in self.threads.values()) for k in COUNTS}
        return max(self.turns, live, key=lambda u: (u["input_tokens"], u["output_tokens"]))

    def cost(self) -> float:
        return max(self.dollars, price(self.model, self.turns, short=True))


def counts(row: object, kind: str, *keys: str) -> Tokens | None:
    """The three token counts in a row of this kind, or None if it isn't one Codex would write."""
    found = fields(row)
    if found.get("type") != kind:
        return None
    for key in keys:
        found = fields(found.get(key))
    return token_counts(found, COUNTS)


def price(model: str, used: Tokens, *, short: bool = False) -> float:
    """Dollars for one request, or for a whole run at short prices."""
    new, cached, out = RATES[model]
    if used["input_tokens"] > LONG and not short:
        new, cached, out = 2 * new, 2 * cached, 1.5 * out
    kept = min(used["cached_input_tokens"], used["input_tokens"])
    return ((used["input_tokens"] - kept) * new + kept * cached + used["output_tokens"] * out) / 1e6


def lend(home: Path, owned: Callable[[Path], object]) -> None:
    """Put the login in the run's home. The agent's HOME is home/home."""
    folder = home / "home/.codex"
    if folder.is_symlink():  # never follow a link the agent made
        folder.unlink()
    folder.mkdir(exist_ok=True, mode=0o700)
    (folder / "auth.json").unlink(missing_ok=True)
    shutil.copyfile(LOGIN, folder / "auth.json")
    os.chmod(folder / "auth.json", 0o600)
    owned(folder)


def take_back(home: Path) -> None:
    """A team's agents each have a copy, and one that never renewed its own must not undo another's."""
    path = home / "home/.codex/auth.json"
    if not path.parent.is_symlink():
        reclaim(path, LOGIN, older)


def older(text: str) -> bool:
    """Was this login renewed before the one we hold? Times are ISO 8601 in UTC, so they sort as text."""
    mine, held = (fields(json.loads(t)).get("last_refresh") for t in (text, LOGIN.read_text()))
    return isinstance(mine, str) and isinstance(held, str) and mine < held


def last_words(log: Path) -> str:
    last = ""
    for row in rows(log):
        if row.get("type") in ("item.started", "item.completed"):
            item = fields(row.get("item"))
            last = item.get("text") or item.get("command") or last
    return one_line(last)
