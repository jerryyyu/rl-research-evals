"""Run OpenAI's Codex CLI as the agent, in the same sealed box as Claude Code. box.py calls this for gpt- models.

The login lives in /root/codex, which only root can read. It is copied into a run's own home while the agent works,
and taken away before anything is graded. Like Claude's key, the agent itself could read it during the run.
"""
import json, os, re, shutil, subprocess
from pathlib import Path

NAME, VERSION = "codex", "0.180.0"
LOGIN = Path("/root/codex/auth.json")
HOSTS = {"chatgpt": "chatgpt.com:443,auth.openai.com:443", "apikey": "api.openai.com:443"}
# Dollars per million tokens: input, cached input, output. Standard short-context API prices from
# https://developers.openai.com/api/docs/pricing/ on December 26, 2026. A request with more than LONG input tokens costs
# twice as much for input and 1.5 times for output. Cache writes cost more too, and are not counted.
RATES = {"gpt-6.3-astra": (8, .40, 40), "gpt-6.2-sol": (2, .10, 10), "gpt-6.1-terra": (1, .05, 5), "gpt-6-luna": (.10, .01, .50)}
FLAGS = ("--json", "--skip-git-repo-check", "--ignore-user-config", "--ignore-rules",
         "--dangerously-bypass-approvals-and-sandbox",  # the box is the sandbox
         "--dangerously-bypass-hook-trust")  # so the clock hook runs without someone approving it by hand
SETTINGS = ("mcp_servers={}", "analytics.enabled=false", "feedback.enabled=false", "check_for_update_on_startup=false",
            "features.plugins=false", "features.apps=false", 'cli_auth_credentials_store="file"',
            "features.multi_agent=false", "features.multi_agent_v2=false")
LONG = 272_000
COUNTS = ("input_tokens", "cached_input_tokens", "output_tokens")


def mine(model):
    return model.startswith("gpt-")


def check(model, effort):
    if model not in RATES:
        raise SystemExit(f"No price for {model!r}, so its cap could not be kept. Known: {', '.join(RATES)}")
    if effort == "max":
        raise SystemExit("Use low, medium, high or xhigh for a gpt- model.")
    if not LOGIN.is_file():
        raise SystemExit("Codex is not logged in on this machine. Run ./fly-e2e.sh login first.")


def install(sh):
    sh(["npm", "install", "-g", "--silent", f"@openai/codex@{VERSION}"])
    for args in (["exec"], ["exec", "resume"]):
        text = subprocess.run(["codex", *args, "--help"], check=True, capture_output=True, text=True).stdout
        if missing := [f for f in (*FLAGS, "--effort", "--web-search", "--model") if f not in text]:
            raise RuntimeError(f"codex {' '.join(args)} has no {', '.join(missing)}")


def clock_setting(settings):
    """Claude's clock hook, in Codex's form. Codex's PostToolUse also runs after a command that failed."""
    command = json.loads(settings)["hooks"]["PostToolUse"][0]["hooks"][0]["command"]
    return f'hooks.PostToolUse=[{{hooks=[{{type="command",command={json.dumps(command)},timeout=10}}]}}]'


def command(model, effort, prompt, clock, thread=None, extra=()):
    cmd = ["codex", "exec", *(["resume"] if thread else []), *FLAGS, "--web-search", "disabled", "--model", model, "--effort", effort]
    for setting in (*SETTINGS, clock_setting(clock), *extra):
        cmd += ["-c", setting]
    return cmd + ([thread, prompt] if thread else ["--no-subagents", prompt])


def kind():
    return "apikey" if json.loads(LOGIN.read_text()).get("OPENAI_API_KEY") else "chatgpt"


def hosts():
    return HOSTS[kind()]


def env():
    return {"CODEX_HOME": "/home/agent/.codex"}


def known():
    return secrets(LOGIN.read_text())


def rows(path):
    with open(path, errors="replace") as f:
        for line in f:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict):
                yield row


def thread(log):
    return next((r["thread_id"] for r in rows(log) if r.get("type") == "thread.started"), None) if Path(log).exists() else None


class Meter:
    """The tokens and estimated cost of one run so far. It only goes up, even if the agent deletes Codex's session files.

    Codex adds its running totals to a session file after every model request. The step between two totals is one request,
    which is what decides between short and long prices. The log has a total only when a turn ends: it is the fallback.
    Totals count from the start of the conversation, also after a resume. Each file is read from where the last look ended."""

    def __init__(self, model, log, home):
        self.model, self.log, self.home = model, Path(log), Path(home)
        self.seen, self.threads, self.turns, self.dollars = {}, {}, dict.fromkeys(COUNTS, 0), 0.0

    def new(self, path):
        """The complete lines added since the last look."""
        try:
            if path.is_symlink() or not path.is_file():
                return
            start = self.seen.get(path, 0)
            with open(path, "rb") as f:
                if f.seek(0, 2) < start:
                    start = 0
                f.seek(start)
                for line in f:
                    if not line.endswith(b"\n"):
                        break
                    start += len(line)
                    if b"token_count" in line or b"turn.completed" in line:
                        try:
                            yield json.loads(line)
                        except ValueError:
                            pass
            self.seen[path] = start
        except OSError:  # moved while being read
            return

    def look(self):
        for row in self.new(self.log):
            if total := counts(row, "turn.completed", "usage"):
                self.turns = {k: max(self.turns[k], total[k]) for k in COUNTS}
        for path in (self.home / "home/.codex/sessions").rglob("rollout-*.jsonl"):
            for row in self.new(path):
                total = counts(row.get("payload") if isinstance(row, dict) else None, "token_count", "info", "total_token_usage")
                if not total:
                    continue
                old = self.threads.setdefault(path.stem[-36:], dict.fromkeys(COUNTS, 0))  # the name ends with the thread's id
                step = {k: max(0, total[k] - old[k]) for k in COUNTS}
                self.dollars += price(self.model, step)
                old.update({k: old[k] + step[k] for k in COUNTS})
        return self

    def tokens(self):
        live = {k: sum(t[k] for t in self.threads.values()) for k in COUNTS}
        return max(self.turns, live, key=lambda u: (u["input_tokens"], u["output_tokens"]))

    def cost(self):
        return max(self.dollars, price(self.model, self.turns, short=True))


def counts(row, kind, *keys):
    """The three token counts in a row of this kind, or None if it isn't one Codex would write."""
    if not isinstance(row, dict) or row.get("type") != kind:
        return None
    for key in keys:
        row = row.get(key)
        if not isinstance(row, dict):
            return None
    found = {k: row.get(k, 0) for k in COUNTS}
    return found if all(type(v) is int and v >= 0 for v in found.values()) else None


def price(model, used, short=False):
    """Dollars for one request, or for a whole run at short prices."""
    new, cached, out = RATES[model]
    if used["input_tokens"] > LONG and not short:
        new, cached, out = 2 * new, 2 * cached, 1.5 * out
    kept = min(used["cached_input_tokens"], used["input_tokens"])
    return ((used["input_tokens"] - kept) * new + kept * cached + used["output_tokens"] * out) / 1e6


def lend(home, owned):
    """Put the login in the run's home. The agent's HOME is home/home."""
    folder = Path(home) / "home/.codex"
    if folder.is_symlink():  # never follow a link the agent made
        folder.unlink()
    folder.mkdir(exist_ok=True, mode=0o700)
    (folder / "auth.json").unlink(missing_ok=True)
    shutil.copyfile(LOGIN, folder / "auth.json")
    os.chmod(folder / "auth.json", 0o600)
    owned(folder)


def take_back(home):
    """Remove the login from the run's home. Codex may have renewed it, so keep the newer one. A team's agents each have a
    copy, and one that never renewed its own must not undo another's."""
    path = Path(home) / "home/.codex/auth.json"
    if path.parent.is_symlink():
        return
    if path.is_file() and not path.is_symlink():
        try:
            text = path.read_text()
            if isinstance(json.loads(text), dict) and secrets(text) and not older(text):
                new = LOGIN.with_name("auth.new")
                new.touch(mode=0o600)
                new.write_text(text)
                new.replace(LOGIN)
        except ValueError:
            pass
    path.unlink(missing_ok=True)


def older(text):
    """Was this login renewed before the one we hold? Times are ISO 8601 in UTC, so they sort as text."""
    mine, held = (json.loads(t).get("last_refresh") for t in (text, LOGIN.read_text()))
    return isinstance(mine, str) and isinstance(held, str) and mine < held


def secrets(text):
    """Every long string in a login file, so copies of it can be found."""
    found = []

    def walk(x):
        if isinstance(x, dict):
            for v in x.values():
                walk(v)
        elif isinstance(x, str) and len(x) >= 40:
            found.append(x.encode())
    walk(json.loads(text))
    return found


def scrub(folders, known, block=1 << 24):
    """Blank any copy of the login the agent left in its files. Returns the files changed. Reads in blocks, because an
    agent can leave gigabytes of training data."""
    changed, lap = [], max(map(len, known), default=1) - 1
    for folder in folders:
        for path in Path(folder).rglob("*"):
            if path.is_symlink() or not path.is_file():
                continue
            with open(path, "r+b") as f:
                start = 0
                while data := f.read(block + lap):
                    clean = data
                    for s in known:
                        clean = clean.replace(s, b"x" * len(s))
                    if clean != data:
                        f.seek(start)
                        f.write(clean)
                        if path.name not in changed:
                            changed.append(path.name)
                    start += block
                    f.seek(start)
    return changed


def last_words(log):
    last = ""
    for row in rows(log) if Path(log).exists() else ():
        if row.get("type") in ("item.started", "item.completed"):
            item = row.get("item") or {}
            last = item.get("text") or item.get("command") or last
    return re.sub(r"\s+", " ", last)
