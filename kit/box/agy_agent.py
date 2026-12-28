"""Run Google's Antigravity CLI (agy) as the agent, in the same sealed box as Claude Code. box.py calls this for gemini- models.

It uses either a Google account login in /root/agy (with file-based token storage) or a Gemini API key in /root/gemini.key,
both readable by root alone. The login is lent to the agent during its run and taken back before anything is graded, and
copies left behind are blanked out. Like Claude's key, the agent itself could read it during the run.
"""
import hashlib, json, os, re, shlex, shutil, subprocess, sys, tempfile, time, urllib.error, urllib.request
from pathlib import Path

from agy_hook import ALLOWED
from codex_agent import rows, secrets  # noqa: F401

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
ROOTS = next((p for p in map(Path, ("/etc/ssl/certs/ca-certificates.crt", "/etc/ssl/cert.pem")) if p.is_file()), None)  # Debian, macOS
TRUST = Path("/opt/rl-gate/trust.pem")  # what agy trusts: the usual certificates and the gate's
# Google OAuth access (ya29.*) and refresh (1//*) tokens, to blank mid-turn renewals that take_back never saw.
# Refresh tokens start with 1//0 and are about 100 characters long. Asking for 40 leaves floor divisions and comments in a bot's code alone.
TOKEN_RE = re.compile(rb"ya29\.[A-Za-z0-9._-]{20,}|1//0[A-Za-z0-9_-]{40,}")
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
    if not KEY.is_file() and not LOGIN.is_file():
        raise SystemExit("Antigravity is not logged in on this machine. Run ./fly-e2e.sh login gemini first.")


def install(sh, mode=None):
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


def check_key(path=None):
    """List the models, which is free. The CLI itself would only notice a bad key in the middle of a run."""
    ask = urllib.request.Request(f"https://{API}/v1beta/models?pageSize=1000", headers={"x-goog-api-key": key(path)})
    try:
        with urllib.request.urlopen(ask, timeout=30) as reply:
            names = {m["name"].removeprefix("models/") for m in json.load(reply)["models"]}
    except urllib.error.HTTPError as exc:
        raise SystemExit(f"Google refused the Gemini key (error {exc.code}).") from None
    print("The Gemini key works. Models it lists that can be run here:", ", ".join(m for m in RATES if m in names) or "none")


def key(path=None):
    return (path or KEY).read_text().strip()


def known():
    if kind() == "apikey":
        return [key().encode()]
    text = LOGIN.read_text()
    found = secrets(text)
    if isinstance(email := json.loads(text).get("id_token_email"), str) and email:
        found.append(email.encode())
    return found


def kind():
    return "apikey" if KEY.is_file() else "google"


def hosts():
    return HOSTS[kind()]


def certify():
    """Make the certificate with which the gate answers for Google's hosts. Its signing key is thrown away."""
    if CERT.is_file() and TRUST.is_file():
        return
    CERT.parent.mkdir(parents=True, exist_ok=True)
    CERT.parent.chmod(0o700)
    TRUST.parent.mkdir(parents=True, exist_ok=True)
    names = sorted({e.split(":")[0] for v in HOSTS.values() for e in v.split(",")})
    with tempfile.TemporaryDirectory(dir=CERT.parent) as tmp:
        def openssl(*args):
            subprocess.run(["openssl", *args], cwd=tmp, check=True, capture_output=True)
        new = ("-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes")
        openssl("req", "-x509", *new, "-keyout", "ca.key", "-out", "ca.pem", "-days", "30", "-subj", "/CN=The box's gate",
                "-addext", "keyUsage=critical,keyCertSign")
        openssl("req", *new, "-keyout", "gate.key", "-out", "gate.csr", "-subj", "/CN=gate")
        (Path(tmp) / "ext").write_text("basicConstraints=CA:FALSE\nkeyUsage=digitalSignature\nextendedKeyUsage=serverAuth\n"
                                       "subjectAltName=" + ",".join(f"DNS:{n}" for n in names))
        openssl("x509", "-req", "-in", "gate.csr", "-CA", "ca.pem", "-CAkey", "ca.key", "-CAcreateserial", "-days", "30",
                "-extfile", "ext", "-out", "gate.crt")
        read = lambda n: (Path(tmp) / n).read_text()
        CERT.touch(mode=0o600)
        CERT.write_text(read("gate.crt") + read("gate.key"))
        TRUST.write_text(ROOTS.read_text() + "\n" + read("ca.pem"))
        TRUST.chmod(0o644)


def env():
    base = {"AGY_CLI_DISABLE_AUTO_UPDATE": "true", "SSL_CERT_FILE": str(TRUST)}
    if kind() == "apikey":
        return {**base, "GEMINI_API_KEY": key()}
    return {**base, "AGY_CLI_FORCE_FILE_TOKEN_STORAGE": "1"}


def lend(home, owned):
    """Write the settings, hooks and (for plan login) token afresh before every turn. The agent's HOME is home/home."""
    folder = Path(home) / "home/.gemini"
    for path in (folder, folder / "config", folder / "antigravity-cli", folder / "antigravity-cli/cache"):
        if path.is_symlink():  # never follow a link the agent made
            path.unlink()
        path.mkdir(exist_ok=True)
    run = [{"command": shlex.join([sys.executable, "-I", str(HOOK)]), "timeout": 10}]
    settings = {"modelProvider": "gemini"} if kind() == "apikey" else {}
    for path, content in ((folder / "antigravity-cli/settings.json", settings),
                          (folder / "config/hooks.json", {"box": {"PreInvocation": run, "PreToolUse": [{"matcher": "*", "hooks": run}]}})):
        path.unlink(missing_ok=True)
        path.write_text(json.dumps(content))
    cli_dir = folder / "antigravity-cli"
    token = cli_dir / LOGIN.name
    token.unlink(missing_ok=True)
    if kind() == "google":
        shutil.copyfile(LOGIN, token)
        os.chmod(token, 0o600)
        for rel in LOGIN_EXTRA:
            src = LOGIN.parent / rel
            dst = cli_dir / rel
            dst.unlink(missing_ok=True)
            if src.is_file():
                shutil.copyfile(src, dst)
                os.chmod(dst, 0o600)
    owned(folder)


def take_back(home):
    """Remove the OAuth login from the run's home. Antigravity may have renewed it, so keep the newer one."""
    if kind() != "google":
        return
    folder = Path(home) / "home/.gemini"
    if folder.is_symlink():
        folder.unlink()
        return
    cli_dir = folder / "antigravity-cli"
    if cli_dir.is_symlink():
        cli_dir.unlink()
        return
    path = cli_dir / LOGIN.name
    if path.is_file() and not path.is_symlink():
        try:
            text = path.read_text()
            if isinstance(json.loads(text), dict) and secrets(text):
                new = LOGIN.with_name(f"{LOGIN.name}.new")
                new.touch(mode=0o600)
                os.chmod(new, 0o600)
                new.write_text(text)
                new.replace(LOGIN)
        except ValueError:
            pass
    path.unlink(missing_ok=True)
    for rel in LOGIN_EXTRA:
        extra = cli_dir / rel
        if not extra.parent.is_symlink():
            extra.unlink(missing_ok=True)


def scrub(folders, known, block=1 << 24):
    """Blank known secrets and any Google OAuth tokens (including mid-turn renewals) across regular files."""
    changed, lap = [], max(4096, max(map(len, known), default=1) - 1)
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
                    more = len(data) == block + lap
                    # Leave a token that starts in the overlap to the next read, which sees all of it.
                    clean = TOKEN_RE.sub(lambda m: m[0] if more and m.start() >= block else b"x" * len(m[0]), clean)
                    if clean != data:
                        f.seek(start)
                        f.write(clean)
                        if path.name not in changed:
                            changed.append(path.name)
                    if len(data) < block + lap:
                        break
                    start += block
                    f.seek(start)
    return changed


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


def models(log):
    """Distinct model names reported in init, step_update or result events, in order seen."""
    seen = []
    for row in rows(log) if Path(log).exists() else ():
        event = row.get("event")
        body = row.get(event) if event in ("init", "step_update", "result") else None
        if isinstance(body, dict) and isinstance(m := body.get("model"), str) and m and m not in seen:
            seen.append(m)
    return seen


def last_words(log):
    last = ""
    for step in steps(log):
        call = (step.get("tool_info") or {}).get("parameters") or {}
        last = (step.get("text_delta") or "").strip() or call.get("CommandLine") or last
    return re.sub(r"\s+", " ", last)
