"""Antigravity as the agent: the real CLI (if installed) against a stand-in Gemini server, and the parts around it."""
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from test_kit_runs import KIT, box, finish, laptop  # noqa: F401

sys.path.insert(0, str(KIT / "box"))
import agy_agent as agy  # noqa: E402
import agy_hook  # noqa: E402

@pytest.fixture(autouse=True)
def certs(tmp_path, monkeypatch):
    monkeypatch.setattr(agy, "CERT", tmp_path / "root-gate/gate.pem")
    monkeypatch.setattr(agy, "TRUST", tmp_path / "opt-gate/trust.pem")


SECRET = "fake-gemini-key-" + "a1b2c3" * 4
OAUTH_TOKEN = "ya29.fake-oauth-token-" + "d4e5f6" * 6
REFRESH_TOKEN = "1//0fake-refresh-token-" + "7890ab" * 6
AGY = os.environ.get("AGY") or shutil.which("agy")


@pytest.fixture
def key(tmp_path, monkeypatch):
    path = tmp_path / "root-gemini.key"
    path.write_text(SECRET + "\n")
    monkeypatch.setattr(agy, "KEY", path)
    monkeypatch.setattr(agy, "LOGIN", tmp_path / "missing-oauth-token")
    return path


@pytest.fixture
def plan_login(tmp_path, monkeypatch):
    path = tmp_path / "root-agy/.gemini/antigravity-cli/antigravity-oauth-token-unified"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"token": {"access_token": OAUTH_TOKEN, "refresh_token": REFRESH_TOKEN}, "id_token_email": "user@example.com"}))
    (path.parent / "antigravity-oauth-token-unified-session").write_text("")
    (path.parent / "cache").mkdir()
    (path.parent / "cache/onboarding.json").write_text('{"onboardingComplete": true}')
    monkeypatch.setattr(agy, "KEY", tmp_path / "missing-gemini.key")
    monkeypatch.setattr(agy, "LOGIN", path)
    return path


@pytest.fixture
def hook(tmp_path, monkeypatch):
    folder = tmp_path / "clock"
    folder.mkdir()
    shutil.copy2(KIT / "box/agy_hook.py", folder)
    shutil.copy2(KIT.parent / "rleval/clock.py", folder)
    monkeypatch.setattr(agy, "HOOK", folder / "agy_hook.py")


def step(index, new=0, cached=0, out=0, state="DONE", **more):
    return {"event": "step_update", "step_update": {"conversation_id": "c1", "step_index": index, "state": state, **more,
            "usage": {"input_tokens": new, "cache_read_tokens": cached, "output_tokens": out}}}


def result(new, cached, out):
    return {"event": "result", "result": {"usage": {"input_tokens": new, "cache_read_tokens": cached, "output_tokens": out}}}


def write(path, *found):
    with open(path, "a") as f:
        for row in found:
            print(json.dumps(row), file=f)


class Gemini(BaseHTTPRequestHandler):
    """Asks for the tools in calls, one per request, then finishes. Every request uses the same number of tokens."""
    protocol_version = "HTTP/1.1"
    asked, calls = [], []

    def do_POST(self):
        self.asked.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
        name, args = self.calls.pop(0) if self.calls else (None, None)
        part = {"functionCall": {"name": name, "args": args}, "thoughtSignature": "c2ln"} if name else {"text": "Done."}
        body = {"candidates": [{"content": {"role": "model", "parts": [part]}, "finishReason": "STOP", "index": 0}],
                "usageMetadata": {"promptTokenCount": 1000, "cachedContentTokenCount": 600, "candidatesTokenCount": 30,
                                  "thoughtsTokenCount": 20, "totalTokenCount": 1050}}
        data = f"data: {json.dumps(body)}\r\n\r\n".encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


@pytest.mark.skipif(not AGY, reason="needs the Antigravity CLI, on the path or in AGY")
def test_the_real_cli_sees_the_clock_cannot_search_and_resumes(tmp_path, key, hook):
    Gemini.asked = []
    Gemini.calls = [("run_command", {"CommandLine": "echo hi; exit 3", "WaitMsBeforeAsync": 5000, "toolSummary": "x"}),
                    ("search_web", {"query": "cats"}),
                    ("invoke_subagent", {"Subagents": [{"Prompt": "x", "Role": "r", "TypeName": "flash"}]})]
    server = ThreadingHTTPServer(("127.0.0.1", 0), Gemini)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    home, work, log = tmp_path / "run", tmp_path / "work", tmp_path / "agent.jsonl"
    (home / "home").mkdir(parents=True)
    work.mkdir()
    now = int(time.time())
    env = {"PATH": os.environ["PATH"], "HOME": str(home / "home"), "EVAL_STARTED": str(now), "EVAL_ENDS": str(now + 7200),
           "GOOGLE_GEMINI_BASE_URL": f"http://127.0.0.1:{server.server_port}", **agy.env()}

    def go(prompt, thread=None):
        agy.lend(home, lambda p: None)
        with open(log, "a") as f:
            return subprocess.run([AGY, *agy.command("gemini-4-carbon", "medium", prompt, None, thread)[1:]], cwd=work, env=env,
                                  stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT, timeout=50).returncode
    try:
        assert go("Say hi.") == 0, log.read_text()
        meter = agy.Meter("gemini-4-carbon", log)
        first = meter.look().tokens()
        assert go("Carry on.", agy.thread(log)) == 0, log.read_text()
    finally:
        server.shutdown()
    asked = Gemini.asked
    assert len(asked) == 5 and all("gemini-4-carbon:" in path for path, _ in asked)  # no search and no subagent reached Google
    assert asked[0][1]["generationConfig"]["thinkingConfig"]["thinkingLevel"] == "MEDIUM"
    assert "Time check" not in json.dumps(asked[0][1]["contents"])
    assert "Time check: 119 of 120 minutes left" in json.dumps(asked[1][1]["contents"])  # after a command that failed
    assert "Turned off" in json.dumps(asked[2][1]["contents"]) or "turned off" in json.dumps(asked[2][1]["contents"])
    assert "Say hi." in json.dumps(asked[4][1]["contents"])  # the same conversation goes on
    assert first == {"input_tokens": 1600, "cache_read_tokens": 2400, "output_tokens": 200}
    assert meter.look().tokens() == {"input_tokens": 2000, "cache_read_tokens": 3000, "output_tokens": 250}
    assert meter.cost() == pytest.approx(agy.price("gemini-4-carbon", meter.tokens()))
    assert agy.outside(log) == [] and agy.last_words(log) == "Done."


def test_a_gemini_run_hides_its_key_and_records_what_it_used(box, monkeypatch, key):
    seen = []

    def agent(cmd, cwd, env, log, limit, gate=False, home=None, watch=None):
        seen.append((cmd, env, gate))
        assert json.loads((home / "home/.gemini/antigravity-cli/settings.json").read_text()) == {"modelProvider": "gemini"}
        (cwd / "server/notes.txt").write_text(f"key {SECRET}")
        (home / "tmp/copy").write_text(SECRET)
        write(log.name, {"event": "init", "conversation_id": "c1"}, step(1, 100_000, 1_000_000, 50_000, text_delta=SECRET),
              step(2, tool_name="search_web"))
        assert watch() is None
        (cwd / "CLAIM.json").write_text('{"gain": 1}')
        return 0
    monkeypatch.setattr(box, "boxed", agent)
    box.run("gemini-4-hydrogen", "2", "25", "go/scratch", "medium")
    cmd, env, gate = seen[0]
    assert cmd[0] == "agy" and "capped at $25" in cmd[-1] and gate == "generativelanguage.googleapis.com:443=*"
    assert not [k for k in env if "ANTHROPIC" in k or "CLAUDE" in k or "CODEX" in k] and SECRET not in json.dumps(cmd)
    out = next(p for p in box.OUT.iterdir() if p.is_dir())
    info = json.loads((out / "run.json").read_text())
    assert info["agent"] == f"antigravity {agy.VERSION}" and info["ended"] == "finished"
    assert info["tokens"]["cache_read_tokens"] == 1_000_000 and info["spent_usd"] >= .6
    assert info["forbidden_tools_used"] == ["search_web"]
    for path in box.SRV.rglob("*"):
        assert not path.is_file() or SECRET.encode() not in path.read_bytes(), path


def test_a_run_stops_at_its_cap(box, monkeypatch, key):
    def agent(cmd, cwd, env, log, limit, gate=False, home=None, watch=None):
        write(log.name, {"event": "init", "conversation_id": "c1"}, step(1, out=2_000_000))
        assert watch() == "budget spent"
        return "budget spent"
    monkeypatch.setattr(box, "boxed", agent)
    box.run("gemini-4-carbon", "2", "25", "go/scratch", "medium")
    info = json.loads(next(box.OUT.glob("*/run.json")).read_text())
    assert info["ended"] == "budget spent" and info["spent_usd"] == 40 and "forbidden_tools_used" not in info


def test_the_count_ignores_repeats_and_odd_lines_and_never_falls(tmp_path):
    log = tmp_path / "log"
    m = agy.Meter("gemini-4-carbon", log)
    assert m.look().cost() == 0
    write(log, step(1, 10, state="ACTIVE"), step(1, 10), step(1, 10), {"event": "result", "result": None}, ["usage"], step(3, "many"), step(4, -5))
    assert m.look().tokens()["input_tokens"] == 10
    with open(log, "a") as f:
        half = json.dumps(step(5, 7))
        f.write(half[:40])
        f.flush()
        assert m.look().tokens()["input_tokens"] == 10
        f.write(half[40:] + "\n")
    assert m.look().tokens()["input_tokens"] == 17
    write(log, result(30, 0, 0))  # a request that had no step of its own
    assert m.look().tokens()["input_tokens"] == 30 and m.cost() == pytest.approx(agy.price("gemini-4-carbon", m.tokens()))
    write(log, result(5, 0, 0))
    assert m.look().tokens()["input_tokens"] == 30


def test_prices_follow_the_calendar():
    used = {"input_tokens": 1_000_000, "cache_read_tokens": 1_000_000, "output_tokens": 1_000_000}
    assert agy.price("gemini-4-carbon", used, "2026-12-28") == pytest.approx(24.2)
    assert agy.price("gemini-4-carbon", used, "2027-01-11") == pytest.approx(24.2)
    assert agy.price("gemini-4-carbon", used, "2027-01-12") == pytest.approx(25.2)
    assert agy.price("gemini-3.8-flash", used, "2026-12-31") == pytest.approx(4.575)
    assert agy.price("gemini-3.8-flash", used, "2027-01-01") == pytest.approx(9.15)


def test_the_hook_allows_only_files_and_commands(monkeypatch):
    def ask(name):
        return agy_hook.answer({"hookEventName": "PreToolUse", "toolCall": {"name": name}}).get("decision")
    assert ask("run_command") is None and ask("write_file") is None
    assert {ask(n) for n in ("search_web", "read_url_content", "invoke_subagent", "swarm", "run_workflow", "browser_subagent", "call_mcp_tool")} == {"deny"}


def test_unknown_models_efforts_and_missing_keys_are_refused(key):
    agy.check("gemini-4-carbon", "medium")
    agy.check("gemini-4-neon", "xhigh")
    for model, effort, why in (("gemini-99", "medium", "No price"), ("gemini-4-carbon", "xhigh", "effort"), ("gemini-4-carbon", "max", "effort")):
        with pytest.raises(SystemExit, match=why):
            agy.check(model, effort)
    key.unlink()
    with pytest.raises(SystemExit, match="login gemini"):
        agy.check("gemini-4-carbon", "medium")


def test_settings_never_follow_a_link(tmp_path, hook, key):
    (tmp_path / "run/home").mkdir(parents=True)
    (tmp_path / "secret").mkdir()
    (tmp_path / "run/home/.gemini").symlink_to(tmp_path / "secret")
    agy.lend(tmp_path / "run", lambda p: None)
    assert not list((tmp_path / "secret").iterdir()) and (tmp_path / "run/home/.gemini/config/hooks.json").is_file()


def test_a_google_plan_run_lends_renews_and_scrubs_mid_turn_tokens(box, monkeypatch, plan_login):
    seen = []
    mid = "ya29.mid-turn-renewed-token-" + "123456" * 6
    final = "ya29.final-renewed-token-" + "fedcba" * 6

    def agent(cmd, cwd, env, log, limit, gate=False, home=None, watch=None):
        seen.append((cmd, env, gate))
        assert json.loads((home / "home/.gemini/antigravity-cli/settings.json").read_text()) == {}
        tok_path = home / "home/.gemini/antigravity-cli/antigravity-oauth-token-unified"
        assert json.loads(tok_path.read_text())["token"]["access_token"] == OAUTH_TOKEN
        assert (home / "home/.gemini/antigravity-cli/antigravity-oauth-token-unified-session").is_file()
        assert (home / "home/.gemini/antigravity-cli/cache/onboarding.json").is_file()
        # Two mid-turn renewals: mid is overwritten before take_back ever runs
        tok_path.write_text(json.dumps({"token": {"access_token": mid, "refresh_token": REFRESH_TOKEN}}))
        (cwd / "server/notes.txt").write_text(f"old {OAUTH_TOKEN} mid {mid} final {final} ref {REFRESH_TOKEN} user@example.com\nx = 1//2 + 1//n\n")
        tok_path.write_text(json.dumps({"token": {"access_token": final, "refresh_token": REFRESH_TOKEN}}))
        (home / "tmp/copy").write_text(f"{OAUTH_TOKEN} {mid}")
        write(log.name, {"event": "init", "conversation_id": "c1", "init": {"model": "gemini-4-carbon-medium"}},
              step(1, 100_000, 500_000, 20_000, text_delta=f"{OAUTH_TOKEN} {mid}"))
        assert watch() is None
        (cwd / "CLAIM.json").write_text('{"gain": 1}')
        return 0
    monkeypatch.setattr(box, "boxed", agent)
    box.run("gemini-4-carbon", "2", "25", "go/scratch", "medium")
    cmd, env, gate = seen[0]
    assert cmd[0] == "agy" and gate == agy.HOSTS["google"] and "www.googleapis.com:443=/oauth2/v2/userinfo" in gate
    assert env.get("AGY_CLI_FORCE_FILE_TOKEN_STORAGE") == "1" and "GEMINI_API_KEY" not in env
    assert OAUTH_TOKEN not in json.dumps([cmd, env]) and REFRESH_TOKEN not in json.dumps([cmd, env])
    out = next(p for p in box.OUT.iterdir() if p.is_dir())
    info = json.loads((out / "run.json").read_text())
    assert info["agent"] == f"antigravity {agy.VERSION}" and info["login"] == "google" and info["ended"] == "finished"
    assert info["models_seen"] == ["gemini-4-carbon-medium"] and "model_changed" not in info
    assert json.loads(plan_login.read_text())["token"]["access_token"] == final
    for path in box.SRV.rglob("*"):
        if path.is_file():
            data = path.read_bytes()
            for tok in (OAUTH_TOKEN, mid, final, REFRESH_TOKEN, "user@example.com"):
                assert tok.encode() not in data, (path, tok)
    assert "x = 1//2 + 1//n" in (box.SRV / "work" / info["name"] / "server/notes.txt").read_text()


def test_scrub_blanks_pattern_tokens_across_block_boundaries(tmp_path):
    for tok in ("ya29.boundary-token-" + "aB9._-" * 8, "1//0boundary-refresh-" + "zY8_-" * 8):
        for at in range(0, 140, 7):
            p = tmp_path / "f"
            p.write_bytes(b"." * at + tok.encode() + b" 1//2 1//width " + b"." * 50)
            assert agy.scrub([tmp_path], [], block=64) == ["f"]
            out = p.read_bytes()
            assert tok.encode() not in out and b" 1//2 1//width " in out


def test_scrub_blanks_a_token_that_two_reads_share(tmp_path):
    token, block, lap = b"ya29." + b"aB9_" * 50, 8192, 4096
    for at in (block - 100, block, block + 10, block + lap - 300, block + lap - 100, block + lap - 10, 2 * block - 7):
        p = tmp_path / "f"
        p.write_bytes(b" " * at + token + b" " * 3 * block)
        assert agy.scrub([tmp_path], [], block=block) == ["f"]
        assert p.read_bytes() == b" " * at + b"x" * len(token) + b" " * 3 * block, at


def test_scrub_leaves_code_alone(tmp_path):
    code = b"n = 1//number_of_positions_per_worker\nint x = 1//--------------------------------------------------\n"
    (tmp_path / "f").write_bytes(code)
    assert agy.scrub([tmp_path], []) == [] and (tmp_path / "f").read_bytes() == code


def test_model_switch_is_flagged_in_run_json(box, monkeypatch, plan_login):
    def agent(cmd, cwd, env, log, limit, gate=False, home=None, watch=None):
        write(log.name, {"event": "init", "conversation_id": "c1", "init": {"model": "gemini-4-carbon-medium"}},
              step(1, 1000, 0, 100, model="gemini-4-hydrogen-medium"))
        (cwd / "CLAIM.json").write_text('{"gain": 1}')
        return 0
    monkeypatch.setattr(box, "boxed", agent)
    box.run("gemini-4-carbon", "2", "25", "go/scratch", "medium")
    info = json.loads(next(box.OUT.glob("*/run.json")).read_text())
    assert info["models_seen"] == ["gemini-4-carbon-medium", "gemini-4-hydrogen-medium"] and info["model_changed"] is True


def test_plan_login_never_follows_a_link_and_scrubs_moved_copy(tmp_path, hook, plan_login):
    home = tmp_path / "run"
    (home / "home").mkdir(parents=True)
    agy.lend(home, lambda p: None)
    # Agent moves the real folder aside inside home and replaces .gemini with a symlink to root login dir
    moved = home / "home/stashed"
    (home / "home/.gemini").rename(moved)
    (home / "home/.gemini").symlink_to(plan_login.parent)
    agy.take_back(home)
    assert plan_login.is_file() and OAUTH_TOKEN in plan_login.read_text()
    assert not (home / "home/.gemini").exists() and not (home / "home/.gemini").is_symlink()
    # Scrub still blanks the moved regular copy without touching root login
    assert agy.scrub([home], agy.known())
    assert OAUTH_TOKEN.encode() not in (moved / "antigravity-cli/antigravity-oauth-token-unified").read_bytes()
    assert OAUTH_TOKEN in plan_login.read_text()


def test_check_accepts_plan_login_and_refuses_when_missing(plan_login):
    agy.check("gemini-4-carbon", "medium")
    plan_login.unlink()
    with pytest.raises(SystemExit, match="login gemini"):
        agy.check("gemini-4-carbon", "medium")


def test_setup_keeps_other_games_until_requested_game_is_ready(box, monkeypatch, tmp_path):
    kit = tmp_path / "kit"
    (kit / "rleval").mkdir(parents=True)
    (kit / "rleval/clock.py").write_text("")
    games = tmp_path / "games"
    for name in ("go", "go19"):
        (games / name / "start").mkdir(parents=True)
        (games / name / "game.json").write_text(json.dumps({"files": [], "tasks": {"scratch": {"start": "start"}}}))
        (games / name / "start/TASK.md").write_text("You have 6 hours")
    seen_during_setup = []
    monkeypatch.setenv("BOX_TEST", "1")
    monkeypatch.setattr(box, "KIT", kit)
    monkeypatch.setattr(box, "GAMES", games)
    monkeypatch.setattr(box, "CLOCK", tmp_path / "clock/clock.py")
    monkeypatch.setattr(box, "sh", lambda *a, **kw: None)
    monkeypatch.setattr(box, "mark", lambda name: None)
    monkeypatch.setattr(box, "setup_game", lambda name: seen_during_setup.append((name, (games / "go").is_dir())))
    box.setup("go19")
    assert seen_during_setup == [("go19", True)]
    assert (games / "go19").is_dir() and not (games / "go").exists()


def test_login_gemini_keeps_api_key_default_and_adds_plan(laptop):
    start, _, folder = laptop
    fly = folder / "bin/fly"
    fly.write_text(f'#!/bin/sh\necho "$*" >> {folder}/all\ncase "$*" in "machine list"*) echo m1;; esac\n')
    finish(start("login", "gemini", GEMINI_API_KEY=SECRET))
    text = (folder / "all").read_text()
    assert "/root/gemini.key.new" in text and "agy-setup /root/gemini.key.new" in text
    assert text.index("agy-setup /root/gemini.key.new") < text.index("rm -rf /root/agy")
    assert "codex" not in text and SECRET not in text
    (folder / "all").write_text("")
    finish(start("login", "gemini", "plan", GEMINI_API_KEY=SECRET))
    text = (folder / "all").read_text()
    assert "agy-setup plan" in text and "agy login --no-browser" in text and "agy login --status" in text
    assert text.index("agy login --status") < text.index("rm -f /root/gemini.key")
    assert "AGY_CLI_FORCE_FILE_TOKEN_STORAGE=1" in text and "/root/gemini.key.new" not in text and SECRET not in text
    assert start("login", "gemini").wait(30) != 0 and start("login", "gemini", "other").wait(30) != 0
