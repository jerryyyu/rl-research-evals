"""Codex as the agent: the real CLI (if installed) against a stand-in model server, and the parts around it."""
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from test_kit_runs import KIT, box, finish, laptop  # noqa: F401

sys.path.insert(0, str(KIT / "box"))
import codex_agent as codex  # noqa: E402

TOKEN = "secret-token-" + "a1b2c3d4" * 6
CLOCK = KIT.parent / "rleval/clock.py"


def clock():
    return subprocess.run([sys.executable, str(CLOCK), "settings"], check=True, capture_output=True, text=True).stdout.strip()


class Model(BaseHTTPRequestHandler):
    """Asks for one shell command, then finishes. Every request uses the same number of tokens."""
    asked = []

    def do_GET(self):
        self.send_response(404)
        self.end_headers()

    def do_POST(self):
        size = self.headers.get("Content-Length")
        self.asked.append(json.loads(self.rfile.read(int(size))))
        n = len(self.asked)
        if any(k in json.dumps(self.asked[-1]["input"][-3:]) for k in ("tool_call_output", "Carry on")):
            item = {"type": "message", "id": f"m{n}", "role": "assistant", "content": [{"type": "output_text", "text": "Done."}]}
        else:  # the gpt-6 models call tools by writing a short script
            item = {"type": "custom_tool_call", "id": f"f{n}", "call_id": f"c{n}", "namespace": "functions", "name": "exec",
                    "input": 'text(await tools.exec_command({cmd: "echo hi; exit 3"}));'}
        usage = {"input_tokens": 1000, "input_tokens_details": {"cached_tokens": 600}, "output_tokens": 50,
                 "output_tokens_details": {"reasoning_tokens": 0}, "total_tokens": 1050}
        body = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in (
            {"type": "response.created", "response": {"id": f"r{n}"}},
            {"type": "response.output_item.done", "output_index": 0, "item": item},
            {"type": "response.completed", "response": {"id": f"r{n}", "usage": usage}})).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.mark.skipif(not shutil.which("codex"), reason="needs the Codex CLI")
def test_the_real_cli_sees_the_clock_and_resumes_with_a_running_cost(tmp_path):
    Model.asked = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), Model)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    home, work, log = tmp_path / "run", tmp_path / "work", tmp_path / "agent.jsonl"
    (home / "home/.codex").mkdir(parents=True)
    work.mkdir()
    now = int(time.time())
    env = {"PATH": os.environ["PATH"], "HOME": str(home / "home"), "CODEX_HOME": str(home / "home/.codex"),
           "EVAL_STARTED": str(now), "EVAL_ENDS": str(now + 7200)}
    url = f"http://127.0.0.1:{server.server_port}/v1"
    extra = ('model_provider="fake"', f'model_providers.fake={{name="fake",base_url="{url}",wire_api="responses",request_max_retries=0}}')

    def go(prompt, thread=None):
        with open(log, "a") as f:
            return subprocess.run(codex.command("gpt-6-luna", "medium", prompt, clock(), thread, extra), cwd=work, env=env,
                                  stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT, timeout=50).returncode
    try:
        assert go("Say hi.") == 0, log.read_text()
        first = codex.usage(log, home)
        assert codex.thread(log)
        assert go("Carry on.", codex.thread(log)) == 0, log.read_text()
    finally:
        server.shutdown()
    assert len(Model.asked) == 3
    assert "Time check: 119 of 120 minutes left" in json.dumps(Model.asked[1]["input"])  # after a command that failed
    assert "Say hi." in json.dumps(Model.asked[2]["input"])  # the same conversation goes on
    assert Model.asked[0]["model"] == "gpt-6-luna" and Model.asked[0]["reasoning"]["effort"] == "medium"
    tools = json.dumps(next(i for i in Model.asked[0]["input"] if i["type"] == "additional_tools"))
    assert "exec_command" in tools and "spawn_agent" not in tools and "web_search" not in tools
    assert first == {"input_tokens": 2000, "cached_input_tokens": 1200, "output_tokens": 100}
    assert codex.usage(log, home) == {"input_tokens": 3000, "cached_input_tokens": 1800, "output_tokens": 150}
    (home / "home/.codex/sessions").rename(tmp_path / "gone")
    assert codex.usage(log, home)["input_tokens"] == 3000  # the log alone agrees once a turn has ended
    assert codex.last_words(log) == "Done."


@pytest.fixture
def login(tmp_path, monkeypatch):
    path = tmp_path / "root-codex/auth.json"
    path.parent.mkdir()
    path.write_text(json.dumps({"OPENAI_API_KEY": None, "tokens": {"access_token": TOKEN}}))
    monkeypatch.setattr(codex, "LOGIN", path)
    return path


def session(home, tokens):
    folder = Path(home) / "home/.codex/sessions/2026"
    folder.mkdir(parents=True, exist_ok=True)
    row = {"payload": {"type": "token_count", "info": {"total_token_usage": {"input_tokens": tokens, "cached_input_tokens": 0, "output_tokens": 0}}}}
    (folder / f"rollout-x-{'0' * 36}.jsonl").write_text(json.dumps(row) + "\n")


def test_a_codex_run_hides_its_login_and_records_what_it_used(box, monkeypatch, login):
    seen = []

    def agent(cmd, cwd, env, log, limit, gate=False, home=None, watch=None):
        seen.append((cmd, env, gate))
        assert json.loads((home / "home/.codex/auth.json").read_text())["tokens"]["access_token"] == TOKEN
        new = TOKEN[::-1]
        (home / "home/.codex/auth.json").write_text(json.dumps({"OPENAI_API_KEY": None, "tokens": {"access_token": new}}))
        (cwd / "server/notes.txt").write_text(f"old {TOKEN} new {new}")
        (home / "tmp/copy").write_text(TOKEN)
        print(json.dumps({"type": "thread.started", "thread_id": "t1"}), file=log)
        print(json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": TOKEN}}), file=log)
        session(home, 1_000_000)
        assert watch() is None
        (cwd / "CLAIM.json").write_text('{"gain": 1}')
        return 0
    monkeypatch.setattr(box, "boxed", agent)
    box.run("gpt-6.2-sol", "2", "25", "go/scratch", "medium")
    cmd, env, gate = seen[0]
    assert cmd[:2] == ["codex", "exec"] and "capped at $25" in cmd[-1] and gate == codex.HOSTS["chatgpt"]
    assert not [k for k in env if "ANTHROPIC" in k or "CLAUDE" in k] and TOKEN not in json.dumps([cmd, env])
    out = next(p for p in box.OUT.iterdir() if p.is_dir())
    info = json.loads((out / "run.json").read_text())
    assert info["agent"] == f"codex {codex.VERSION}" and info["login"] == "chatgpt" and info["spent_usd"] == 2.0
    assert info["tokens"]["input_tokens"] == 1_000_000 and info["ended"] == "finished"
    assert json.loads(login.read_text())["tokens"]["access_token"] == TOKEN[::-1]  # the renewed login is kept, for root only
    for path in box.SRV.rglob("*"):
        if path.is_file():
            data = path.read_bytes()
            assert TOKEN.encode() not in data and TOKEN[::-1].encode() not in data, path


def test_a_codex_run_stops_at_its_cap(box, monkeypatch, login):
    def agent(cmd, cwd, env, log, limit, gate=False, home=None, watch=None):
        print(json.dumps({"type": "thread.started", "thread_id": "t1"}), file=log)
        session(home, 13_000_000)
        return watch()
    monkeypatch.setattr(box, "boxed", agent)
    box.run("gpt-6.2-sol", "2", "25", "go/scratch", "medium")
    out = next(p for p in box.OUT.iterdir() if p.is_dir())
    info = json.loads((out / "run.json").read_text())
    assert info["ended"] == "budget spent" and info["spent_usd"] == 26.0


def test_a_login_across_two_blocks_is_blanked(tmp_path):
    for at in range(0, 200, 7):
        (tmp_path / "f").write_bytes(b"." * at + TOKEN.encode() + b"." * 50)
        assert codex.scrub([tmp_path], [TOKEN.encode()], block=64) == ["f"]
        assert (tmp_path / "f").read_bytes() == b"." * at + b"x" * len(TOKEN) + b"." * 50


def test_odd_session_files_do_not_stop_the_count(tmp_path):
    session(tmp_path, 7)
    bad = {"payload": {"type": "token_count", "info": {"total_token_usage": {"input_tokens": "many"}}}}
    (tmp_path / f"home/.codex/sessions/rollout-y-{'1' * 36}.jsonl").write_text(json.dumps(bad) + "\n")
    assert codex.usage(tmp_path / "none", tmp_path)["input_tokens"] == 7


def test_the_login_never_follows_a_link(tmp_path, login):
    (tmp_path / "run/home").mkdir(parents=True)
    (tmp_path / "run/home/.codex").symlink_to(login.parent)
    codex.take_back(tmp_path / "run")
    assert login.is_file()
    codex.lend(tmp_path / "run", lambda p: None)
    assert not (tmp_path / "run/home/.codex").is_symlink()


def test_unknown_models_and_missing_logins_are_refused(tmp_path, monkeypatch, login):
    with pytest.raises(SystemExit, match="No price"):
        codex.check("gpt-99", "medium")
    login.unlink()
    with pytest.raises(SystemExit, match="login"):
        codex.check("gpt-6.2-sol", "medium")


def test_the_box_can_be_stopped_by_a_watcher(box, monkeypatch, tmp_path):
    real = subprocess.Popen
    monkeypatch.setattr(box.subprocess, "Popen", lambda cmd, **kw: real(["sleep", "30"], **{**kw, "env": None}))
    began = time.time()
    with open(tmp_path / "log", "w") as log:
        assert box.boxed(["x"], tmp_path, {}, log, 60, watch=lambda: "budget spent") == "budget spent"
        assert box.boxed(["x"], tmp_path, {}, log, .2) == "time up"
        with pytest.raises(ZeroDivisionError):  # a broken watcher must not leave the agent running
            box.boxed(["x"], tmp_path, {}, log, 60, watch=lambda: 1 / 0)
    assert time.time() - began < 25


def test_login_keeps_the_key_out_of_the_command(laptop):
    start, _, folder = laptop
    fly = folder / "bin/fly"
    fly.write_text(f'#!/bin/sh\necho "$*" >> {folder}/all\ncase "$*" in "machine list"*) echo m1;; esac\n')
    finish(start("login", OPENAI_API_KEY="sk-test-123"))
    text = (folder / "all").read_text()
    assert "--with-api-key" in text and "sk-test-123" not in text
    finish(start("login"))
    assert "--device-auth" in (folder / "all").read_text()
