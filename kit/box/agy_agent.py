"""Run Google's Antigravity CLI (agy) as the agent, in the same sealed box as Claude Code. box.py calls this for gemini- models.

It uses a Gemini API key, kept in /root/gemini.key, which only root can read. The agent gets it in its environment, and copies
it leaves behind are blanked out before anything is graded. Like Claude's key, the agent itself could read it during the run.
"""
import hashlib, json, re, shlex, shutil, sys, time, urllib.error, urllib.request
from pathlib import Path

from agy_hook import ALLOWED
from codex_agent import rows, scrub  # noqa: F401  box.py uses scrub from here

NAME, VERSION = "antigravity", "1.6.4"
# The installer only offers the newest version, so this is the file it fetched for 1.6.4, with Google's checksum.
URL = "https://storage.googleapis.com/antigravity-public/antigravity-cli/1.6.4-4620199824064512/linux-x64/cli_linux_x64.tar.gz"
SHA512 = "ec5844c3130cd78b9ccdb10ec9bf6f6ec960933b4cc3efe7c23c6a80b4635591d2a4b3cc9d8e25c5afe0b60adddca3452cbea67112bade42f09240ad5e1d3272"
BINARY = Path("/usr/local/bin/agy")
KEY = Path("/root/gemini.key")
HOOK = Path("/opt/rl-clock/agy_hook.py")
API = "generativelanguage.googleapis.com"
# Standard paid prices from https://ai.google.dev/gemini-api/docs/pricing on December 28, 2026: the first day (UTC) they
# apply, then dollars per million tokens of new input, cached input and output, which includes thinking. From January 12,
# 2027 Gemini 4 also charges 1.25 times for input it writes to its cache. The CLI doesn't say how much that is, so all new
# input is counted at that price: the estimate can be a little high, never low.
RATES = {
    "gemini-4-carbon": (("2026-01-01", 4, .20, 20), ("2027-01-12", 5, .20, 20)),
    "gemini-4-neon": (("2026-01-01", 3, .15, 15), ("2027-01-12", 3.75, .15, 15)),
    "gemini-4-hydrogen": (("2026-01-01", 1.5, .075, 7.5), ("2027-01-12", 1.875, .075, 7.5)),
    "gemini-3.8-flash": (("2026-01-01", .75, .075, 3.75), ("2027-01-01", 1.5, .15, 7.5)),
}
XHIGH = {"gemini-4-neon", "gemini-4-hydrogen"}
COUNTS = ("input_tokens", "cache_read_tokens", "output_tokens")  # here input leaves out what came from the cache


def mine(model):
    return model.startswith("gemini-")


def check(model, effort):
    if model not in RATES:
        raise SystemExit(f"No price for {model!r}, so its cap could not be kept. Known: {', '.join(RATES)}")
    if effort not in ("low", "medium", "high", *(["xhigh"] if model in XHIGH else [])):
        raise SystemExit(f"{model} has no {effort!r} effort.")
    if not KEY.is_file():
        raise SystemExit("There is no Gemini key on this machine. Run ./fly-e2e.sh login gemini first.")


def install(sh):
    check_key()
    tar = Path("/root/agy.tar.gz")
    sh(["curl", "-fsSL", "--retry", "3", "-o", tar, URL])
    with open(tar, "rb") as f:
        if hashlib.file_digest(f, "sha512").hexdigest() != SHA512:
            raise RuntimeError("The Antigravity download does not match its checksum")
    sh(["tar", "xzf", tar, "-C", "/root", "antigravity"])
    tar.unlink()
    shutil.move("/root/antigravity", BINARY)
    BINARY.chmod(0o755)
    sh([BINARY, "--version"])


def check_key():
    """List the models, which is free. The CLI itself would only notice a bad key in the middle of a run."""
    ask = urllib.request.Request(f"https://{API}/v1beta/models?pageSize=1000", headers={"x-goog-api-key": key()})
    try:
        with urllib.request.urlopen(ask, timeout=30) as reply:
            names = {m["name"].removeprefix("models/") for m in json.load(reply)["models"]}
    except urllib.error.HTTPError as exc:
        raise SystemExit(f"Google refused the Gemini key (error {exc.code}).") from None
    print("The Gemini key works. Models it lists that can be run here:", ", ".join(m for m in RATES if m in names) or "none")


def key():
    return KEY.read_text().strip()


def known():
    return [key().encode()]


def kind():
    return "apikey"


def hosts():
    return f"{API}:443"


def env():
    return {"GEMINI_API_KEY": key(), "AGY_CLI_DISABLE_AUTO_UPDATE": "true"}


def lend(home, owned):
    """Write the settings and hooks afresh before every turn. The agent's HOME is home/home."""
    folder = Path(home) / "home/.gemini"
    for path in (folder, folder / "config", folder / "antigravity-cli"):
        if path.is_symlink():  # never follow a link the agent made
            path.unlink()
        path.mkdir(exist_ok=True)
    run = [{"command": shlex.join([sys.executable, "-I", str(HOOK)]), "timeout": 10}]
    for path, content in ((folder / "antigravity-cli/settings.json", {"modelProvider": "gemini"}),
                          (folder / "config/hooks.json", {"box": {"PreInvocation": run, "PreToolUse": [{"matcher": "*", "hooks": run}]}})):
        path.unlink(missing_ok=True)
        path.write_text(json.dumps(content))
    owned(folder)


def take_back(home):
    """Nothing to do: the key was only in the agent's environment."""


def command(model, effort, prompt, clock, thread=None):
    """clock is Claude's setting. Here the clock is one of the hooks that lend writes."""
    return ["agy", "--model", model, "--effort", effort, "--dangerously-skip-permissions",  # the box is the sandbox
            "--disable-slash-commands", "--output-format", "stream-json", *(["--conversation", thread] if thread else []), "-p", prompt]


def thread(log):
    return next((r.get("conversation_id") for r in rows(log) if r.get("event") == "init"), None) if Path(log).exists() else None


def steps(log):
    for row in rows(log) if Path(log).exists() else ():
        if row.get("event") == "step_update" and isinstance(row.get("step_update"), dict):
            yield row["step_update"]


class Meter:
    """The tokens and estimated cost of one run so far, from the log, which the agent cannot reach.

    Every finished model request is a step in the log with its own tokens. The total at the end of a turn covers the whole
    conversation; it is used if it is higher, in case a request had no step of its own."""

    def __init__(self, model, log, home=None):
        self.model, self.log, self.at = model, Path(log), 0
        self.steps, self.total, self.dollars = {}, dict.fromkeys(COUNTS, 0), 0.0

    def look(self):
        if not self.log.exists():
            return self
        with open(self.log, "rb") as f:
            f.seek(self.at)
            for line in f:
                if not line.endswith(b"\n"):
                    break
                self.at += len(line)
                if b'"usage"' in line:
                    try:
                        self.add(json.loads(line))
                    except ValueError:
                        pass
        return self

    def add(self, row):
        event = row.get("event") if isinstance(row, dict) else None
        body = row.get(event) if event in ("step_update", "result") else None
        used = body.get("usage") if isinstance(body, dict) else None
        if not isinstance(used, dict):
            return
        used = {k: used.get(k, 0) for k in COUNTS}
        if not all(type(v) is int and v >= 0 for v in used.values()):
            return
        if event == "result":
            self.total = {k: max(self.total[k], used[k]) for k in COUNTS}
            return
        old = self.steps.setdefault((body.get("conversation_id"), body.get("step_index")), dict.fromkeys(COUNTS, 0))
        self.dollars += price(self.model, {k: max(0, used[k] - old[k]) for k in COUNTS})
        old.update({k: max(old[k], used[k]) for k in COUNTS})

    def tokens(self):
        live = {k: sum(s[k] for s in self.steps.values()) for k in COUNTS}
        return {k: max(live[k], self.total[k]) for k in COUNTS}

    def cost(self):
        return max(self.dollars, price(self.model, self.total))


def price(model, used, day=None):
    day = day or time.strftime("%Y-%m-%d", time.gmtime())
    new, cached, out = [r[1:] for r in RATES[model] if r[0] <= day][-1]
    return (used["input_tokens"] * new + used["cache_read_tokens"] * cached + used["output_tokens"] * out) / 1e6


def outside(log):
    """Tools that ran although the hook should have refused them. Antigravity ignores a hook that crashes, so look."""
    return sorted({s["tool_name"] for s in steps(log) if s.get("tool_name") and s["tool_name"] not in ALLOWED and s.get("state") == "DONE"})


def last_words(log):
    last = ""
    for step in steps(log):
        call = (step.get("tool_info") or {}).get("parameters") or {}
        last = (step.get("text_delta") or "").strip() or call.get("CommandLine") or last
    return re.sub(r"\s+", " ", last)
