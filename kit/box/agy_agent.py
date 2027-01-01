"""Run Google's Antigravity CLI (agy) as the agent, in the same sealed box as Claude Code. box.py calls this for gemini- models.

It uses either a Google account login in /root/agy (with file-based token storage) or a Gemini API key in /root/gemini.key,
both readable by root alone. The login is lent to the agent during its run and taken back before anything is graded, and
copies left behind are blanked out. Like Claude's key, the agent itself could read it during the run.
"""

from __future__ import annotations

import hashlib
import json
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Collection, Iterable, Iterator
from contextlib import suppress
from pathlib import Path
from typing import Any

import logins
from agy_hook import ALLOWED
from logins import Tokens, fields, one_line, reclaim, rows, secrets, token_counts, whole_lines

NAME, VERSION = "antigravity", "1.6.4"
# The installer only offers the newest version, so this is the file it fetched for 1.6.4, with Google's checksum.
URL = "https://storage.googleapis.com/antigravity-public/antigravity-cli/1.6.4-4620199824064512/linux-x64/cli_linux_x64.tar.gz"
SHA512 = "ec5844c3130cd78b9ccdb10ec9bf6f6ec960933b4cc3efe7c23c6a80b4635591d2a4b3cc9d8e25c5afe0b60adddca3452cbea67112bade42f09240ad5e1d3272"
BINARY = Path("/usr/local/bin/agy")
KEY = Path("/root/gemini.key")
LOGIN = Path("/root/agy/.gemini/antigravity-cli/antigravity-oauth-token-unified")
LOGIN_EXTRA = ("antigravity-oauth-token-unified-session", "cache/onboarding.json")
HOOK = Path("/opt/rl-clock/agy_hook.py")
API = "generativelanguage.googleapis.com"
# "=" makes gate.py check every request: these hosts would also serve public files to a request that names Cloud Storage.
HOSTS = {
    "apikey": f"{API}:443=*",
    "google": "oauth2.googleapis.com:443=*,www.googleapis.com:443=/oauth2/v2/userinfo,"
    "cloudcode-pa.googleapis.com:443=*,daily-cloudcode-pa.googleapis.com:443=*",
}
CERT = Path("/root/gate/gate.pem")  # the gate's certificate and key, for root alone
DEBIAN, MACOS = Path("/etc/ssl/certs/ca-certificates.crt"), Path("/etc/ssl/cert.pem")
ROOTS = DEBIAN if DEBIAN.is_file() else MACOS
TRUST = Path("/opt/rl-gate/trust.pem")  # what agy trusts: the usual certificates and the gate's
# Google OAuth access (ya29.*) and refresh (1//*) tokens, to blank mid-turn renewals that take_back never saw.
# Refresh tokens start with 1//0 and are about 100 characters long. Asking for 40 leaves floor divisions and comments in a bot's code alone.
TOKEN_RE = re.compile(rb"ya29\.[A-Za-z0-9._-]{20,}|1//0[A-Za-z0-9_-]{40,}")
# Standard paid prices from https://ai.google.dev/gemini-api/docs/pricing on December 28, 2026: the first day (UTC) they
# apply, then dollars per million tokens of new input, cached input and output, which includes thinking. From January 12,
# 2027 Gemini 4 also charges 1.25 times for input it writes to its cache. The CLI doesn't say how much that is, so all new
# input is counted at that price: the estimate can be a little high, never low.
RATES = {
    "gemini-4-carbon": (("2026-01-01", 4, 0.20, 20), ("2027-01-12", 5, 0.20, 20)),
    "gemini-4-neon": (("2026-01-01", 3, 0.15, 15), ("2027-01-12", 3.75, 0.15, 15)),
    "gemini-4-hydrogen": (("2026-01-01", 1.5, 0.075, 7.5), ("2027-01-12", 1.875, 0.075, 7.5)),
    "gemini-3.8-flash": (("2026-01-01", 0.75, 0.075, 3.75), ("2027-01-01", 1.5, 0.15, 7.5)),
}
XHIGH = {"gemini-4-neon", "gemini-4-hydrogen"}
COUNTS: tuple[str, ...] = (
    "input_tokens",
    "cache_read_tokens",
    "output_tokens",
)  # here input leaves out what came from the cache


def mine(model: str) -> bool:
    return model.startswith("gemini-")


def check(model: str, effort: str) -> None:
    if model not in RATES:
        raise SystemExit(f"No price for {model!r}, so its cap could not be kept. Known: {', '.join(RATES)}")
    if effort not in ("low", "medium", "high", *(["xhigh"] if model in XHIGH else [])):
        raise SystemExit(f"{model} has no {effort!r} effort.")
    if not KEY.is_file() and not LOGIN.is_file():
        raise SystemExit("Antigravity is not logged in on this machine. Run ./fly-e2e.sh login gemini first.")


def install(sh: Callable[..., None], mode: str | None = None) -> None:
    if mode != "plan":
        check_key(Path(mode) if mode else KEY)
    if BINARY.is_file():
        ver = subprocess.run([BINARY, "--version"], capture_output=True, text=True)
        if ver.returncode == 0 and ver.stdout.strip() == VERSION:
            return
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


def check_key(path: Path) -> None:
    """List the models, which is free. The CLI itself would only notice a bad key in the middle of a run."""
    ask = urllib.request.Request(
        f"https://{API}/v1beta/models?pageSize=1000", headers={"x-goog-api-key": path.read_text().strip()}
    )
    try:
        with urllib.request.urlopen(ask, timeout=30) as reply:
            names = {m["name"].removeprefix("models/") for m in json.load(reply)["models"]}
    except urllib.error.HTTPError as exc:
        raise SystemExit(f"Google refused the Gemini key (error {exc.code}).") from None
    print(
        "The Gemini key works. Models it lists that can be run here:",
        ", ".join(m for m in RATES if m in names) or "none",
    )


def key() -> str:
    return KEY.read_text().strip()


def known() -> list[bytes]:
    if kind() == "apikey":
        return [key().encode()]
    text = LOGIN.read_text()
    email = json.loads(text).get("id_token_email")
    return secrets(text) + ([email.encode()] if isinstance(email, str) and email else [])


def kind() -> str:
    return "apikey" if KEY.is_file() else "google"


def hosts() -> str:
    return HOSTS[kind()]


def certify() -> None:
    """Make the certificate with which the gate answers for Google's hosts. Its signing key is thrown away."""
    if CERT.is_file() and TRUST.is_file():
        return
    CERT.parent.mkdir(parents=True, exist_ok=True)
    CERT.parent.chmod(0o700)
    TRUST.parent.mkdir(parents=True, exist_ok=True)
    names = sorted({e.split(":")[0] for v in HOSTS.values() for e in v.split(",")})
    with tempfile.TemporaryDirectory(dir=CERT.parent) as tmp:

        def openssl(command: str) -> None:
            subprocess.run(["openssl", *shlex.split(command)], cwd=tmp, check=True, capture_output=True)

        new = "-newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes"
        openssl(
            f"""req -x509 {new} -keyout ca.key -out ca.pem -days 30 -subj "/CN=The box's gate" """
            "-addext keyUsage=critical,keyCertSign"
        )
        openssl(f"req {new} -keyout gate.key -out gate.csr -subj /CN=gate")
        (Path(tmp) / "ext").write_text(
            "basicConstraints=CA:FALSE\nkeyUsage=digitalSignature\nextendedKeyUsage=serverAuth\n"
            "subjectAltName=" + ",".join(f"DNS:{n}" for n in names)
        )
        openssl("x509 -req -in gate.csr -CA ca.pem -CAkey ca.key -CAcreateserial -days 30 -extfile ext -out gate.crt")
        cert, private, root = ((Path(tmp) / n).read_text() for n in ("gate.crt", "gate.key", "ca.pem"))
        CERT.touch(mode=0o600)
        CERT.write_text(cert + private)
        TRUST.write_text(ROOTS.read_text() + "\n" + root)
        TRUST.chmod(0o644)


def env() -> dict[str, str]:
    base = {"AGY_CLI_DISABLE_AUTO_UPDATE": "true", "SSL_CERT_FILE": str(TRUST)}
    if kind() == "apikey":
        return {**base, "GEMINI_API_KEY": key()}
    return {**base, "AGY_CLI_FORCE_FILE_TOKEN_STORAGE": "1"}


def lend(home: Path, owned: Callable[[Path], object]) -> None:
    """Write the settings, hooks and (for plan login) token afresh before every turn. The agent's HOME is home/home."""
    certify()
    folder = home / "home/.gemini"
    cli_dir = folder / "antigravity-cli"
    for path in (folder, folder / "config", cli_dir, cli_dir / "cache"):
        if path.is_symlink():  # never follow a link the agent made
            path.unlink()
        path.mkdir(exist_ok=True)
    run = [{"command": shlex.join([sys.executable, "-I", str(HOOK)]), "timeout": 10}]
    hooks = {"box": {"PreInvocation": run, "PreToolUse": [{"matcher": "*", "hooks": run}]}}
    settings = {"modelProvider": "gemini"} if kind() == "apikey" else {}
    for path, content in ((cli_dir / "settings.json", settings), (folder / "config/hooks.json", hooks)):
        path.unlink(missing_ok=True)
        path.write_text(json.dumps(content))
    (cli_dir / LOGIN.name).unlink(missing_ok=True)
    if kind() == "google":
        for name in (LOGIN.name, *LOGIN_EXTRA):
            copy = cli_dir / name
            copy.unlink(missing_ok=True)
            if name == LOGIN.name or (LOGIN.parent / name).is_file():
                shutil.copyfile(LOGIN.parent / name, copy)
                copy.chmod(0o600)
    owned(folder)


def take_back(home: Path) -> None:
    if kind() != "google":
        return
    folder = home / "home/.gemini"
    cli_dir = folder / "antigravity-cli"
    for path in (folder, cli_dir):
        if path.is_symlink():
            path.unlink()
            return
    reclaim(cli_dir / LOGIN.name, LOGIN)
    for name in LOGIN_EXTRA:
        extra = cli_dir / name
        if not extra.parent.is_symlink():
            extra.unlink(missing_ok=True)


def scrub(folders: Iterable[Path], known: Collection[bytes], block: int = 1 << 24) -> list[str]:
    return logins.scrub(folders, known, block, TOKEN_RE)


def command(model: str, effort: str, prompt: str, clock: str | None, thread: str | None = None) -> list[str]:  # noqa: ARG001
    """clock is Claude's setting. Here the clock is one of the hooks that lend writes."""
    cmd = ["agy", "--model", model, "--effort", effort, "--dangerously-skip-permissions"]  # the box is the sandbox
    cmd += ["--disable-slash-commands", "--output-format", "stream-json"]
    return cmd + (["--conversation", thread] if thread else []) + ["-p", prompt]


def thread(log: Path) -> str | None:
    return next((r.get("conversation_id") for r in rows(log) if r.get("event") == "init"), None)


def events(log: Path, *kinds: str) -> Iterator[dict[str, Any]]:
    """What the log's events of these kinds say. An event holds its body under its own name."""
    for row in rows(log):
        kind = row.get("event")
        if kind in kinds and (body := fields(row.get(kind))):
            yield body


class Meter:
    """The tokens and estimated cost of one run so far, from the log, which the agent cannot reach.

    Every finished model request is a step in the log with its own tokens. The total at the end of a turn covers the whole
    conversation; it is used if it is higher, in case a request had no step of its own."""

    def __init__(self, model: str, log: Path, home: Path | None = None) -> None:  # noqa: ARG002  codex's needs it
        self.model, self.log, self.at = model, log, 0
        self.steps: dict[tuple[object, object], Tokens] = {}
        self.total, self.dollars = dict.fromkeys(COUNTS, 0), 0.0

    def look(self) -> Meter:
        if self.log.exists():
            with open(self.log, "rb") as f:
                for line in whole_lines(f, self.at):
                    self.at += len(line)
                    if b'"usage"' in line:
                        with suppress(ValueError):
                            self.add(json.loads(line))
        return self

    def add(self, row: Any) -> None:  # noqa: ANN401  any JSON value
        event = fields(row).get("event")
        body = fields(row.get(event)) if event in ("step_update", "result") else {}
        used = token_counts(fields(body.get("usage")), COUNTS)
        if not used:
            return
        if event == "result":
            self.total = {k: max(self.total[k], used[k]) for k in COUNTS}
            return
        old = self.steps.setdefault((body.get("conversation_id"), body.get("step_index")), dict.fromkeys(COUNTS, 0))
        self.dollars += price(self.model, {k: max(0, used[k] - old[k]) for k in COUNTS})
        old.update({k: max(old[k], used[k]) for k in COUNTS})

    def tokens(self) -> Tokens:
        return {k: max(self.total[k], sum(s[k] for s in self.steps.values())) for k in COUNTS}

    def cost(self) -> float:
        return max(self.dollars, price(self.model, self.total))


def price(model: str, used: Tokens, day: str | None = None) -> float:
    day = day or time.strftime("%Y-%m-%d", time.gmtime())
    _, new, cached, out = [r for r in RATES[model] if r[0] <= day][-1]
    return (used["input_tokens"] * new + used["cache_read_tokens"] * cached + used["output_tokens"] * out) / 1e6


def outside(log: Path) -> list[str]:
    """Tools that ran although the hook should have refused them. Antigravity ignores a hook that crashes, so look."""
    ran = {s.get("tool_name") for s in events(log, "step_update") if s.get("state") == "DONE"}
    return sorted(tool for tool in ran if tool and tool not in ALLOWED)


def models(log: Path) -> list[str]:
    """Distinct model names reported in init, step_update or result events, in order seen."""
    named = [body.get("model") for body in events(log, "init", "step_update", "result")]
    return list(dict.fromkeys(m for m in named if isinstance(m, str) and m))


def report(log: Path, model: str, effort: str) -> dict[str, object]:
    """What run.json says about this agent only, where there is something to say."""
    tools, seen = outside(log), models(log)
    changed = any(m not in (model, f"{model}-{effort}") for m in seen)
    found = {"forbidden_tools_used": tools, "models_seen": seen, "model_changed": changed}
    return {k: v for k, v in found.items() if v}


def last_words(log: Path) -> str:
    last = ""
    for step in events(log, "step_update"):
        call = fields(fields(step.get("tool_info")).get("parameters"))
        last = (step.get("text_delta") or "").strip() or call.get("CommandLine") or last
    return one_line(last)
