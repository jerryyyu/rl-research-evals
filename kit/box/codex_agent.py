"""Run OpenAI's Codex CLI as the agent, in the same sealed box as Claude Code. box.py calls this for gpt- models.

The login lives in /root/codex, which only root can read. It is copied into a run's own home while the agent works,
and taken away before anything is graded. Like Claude's key, the agent itself could read it during the run.
"""
import json, os, re, shutil, subprocess
from pathlib import Path

VERSION = "0.180.0"
LOGIN = Path("/root/codex/auth.json")
HOSTS = {"chatgpt": "chatgpt.com:443,auth.openai.com:443", "apikey": "api.openai.com:443"}
# Dollars per million tokens: input, cached input, output. Standard short-context API prices from
# https://developers.openai.com/api/docs/pricing/ on December 26, 2026. Long requests and cache writes cost more.
RATES = {"gpt-6.3-astra": (8, .40, 40), "gpt-6.2-sol": (2, .10, 10), "gpt-6.1-terra": (1, .05, 5), "gpt-6-luna": (.10, .01, .50)}
FLAGS = ("--json", "--skip-git-repo-check", "--ignore-user-config", "--ignore-rules",
         "--dangerously-bypass-approvals-and-sandbox",  # the box is the sandbox
         "--dangerously-bypass-hook-trust")  # so the clock hook runs without someone approving it by hand
SETTINGS = ("mcp_servers={}", "analytics.enabled=false", "feedback.enabled=false", "check_for_update_on_startup=false",
            "features.plugins=false", "features.apps=false", 'cli_auth_credentials_store="file"',
            "features.multi_agent=false", "features.multi_agent_v2=false")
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


def usage(log, home):
    """Tokens so far. The log has totals only when a turn ends, so also read the session file, which Codex updates after
    every model request. Both count from the start of the conversation, also after a resume; take the higher one."""
    done = dict.fromkeys(COUNTS, 0)
    if Path(log).exists():
        for row in rows(log):
            if row.get("type") == "turn.completed":
                for k in COUNTS:
                    done[k] = max(done[k], (row.get("usage") or {}).get(k) or 0)
    threads = {}
    for path in (Path(home) / "home/.codex/sessions").rglob("rollout-*.jsonl"):
        if path.is_symlink() or not path.is_file():
            continue
        top = threads.setdefault(path.stem[-36:], dict.fromkeys(COUNTS, 0))  # the name ends with the thread's id
        try:
            for row in rows(path):
                data = row.get("payload")
                if isinstance(data, dict) and data.get("type") == "token_count":
                    total = (data.get("info") or {}).get("total_token_usage") or {}
                    top.update({k: max(top[k], total.get(k) or 0) for k in COUNTS})
        except (OSError, AttributeError, TypeError):  # moved while being read, or not written by Codex
            continue
    live = {k: sum(t[k] for t in threads.values()) for k in COUNTS}
    return max(done, live, key=lambda u: (u["input_tokens"], u["output_tokens"]))


def cost(model, used):
    new, cached, out = RATES[model]
    return ((used["input_tokens"] - used["cached_input_tokens"]) * new + used["cached_input_tokens"] * cached + used["output_tokens"] * out) / 1e6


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
    """Remove the login from the run's home. Codex may have renewed it, so keep the newer one."""
    path = Path(home) / "home/.codex/auth.json"
    if path.parent.is_symlink():
        return
    if path.is_file() and not path.is_symlink():
        try:
            text = path.read_text()
            if isinstance(json.loads(text), dict) and secrets(text):
                new = LOGIN.with_name("auth.new")
                new.touch(mode=0o600)
                new.write_text(text)
                new.replace(LOGIN)
        except ValueError:
            pass
    path.unlink(missing_ok=True)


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
