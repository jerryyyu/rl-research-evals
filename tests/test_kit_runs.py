"""The kit's scripts, with stand-ins for Fly and for the agent."""
import importlib.util
import json
import shutil
import subprocess
import tarfile
from pathlib import Path

import pytest

KIT = Path(__file__).resolve().parents[1] / "kit"


@pytest.fixture
def laptop(tmp_path):
    """fly-e2e.sh in an empty folder, with a fly command that only writes down what it was asked."""
    shutil.copy2(KIT / "fly-e2e.sh", tmp_path)
    fly = tmp_path / "bin/fly"
    fly.parent.mkdir()
    fly.write_text(f'#!/bin/sh\ncase "$*" in "machine list"*) echo m1;; *box.py*) echo "$*" >> {tmp_path}/calls;; esac\n')
    fly.chmod(0o755)

    def start(*args, **env):
        return subprocess.Popen([str(tmp_path / "fly-e2e.sh"), *args], env={"PATH": f"{fly.parent}:/usr/bin:/bin", **env},
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def calls():
        return [line.split("box.py ")[1].split() for line in (tmp_path / "calls").read_text().splitlines()]
    return start, calls, tmp_path


def finish(*procs):
    for p in procs:
        out, err = p.communicate(timeout=30)
        assert p.returncode == 0, out + err


def test_every_grade_uses_the_same_games_even_when_started_together(laptop):
    start, calls, folder = laptop
    finish(*(start("grade", f"run{i}", "300", APP=f"app{i}") for i in range(6)))
    finish(start("grade", "later", "1000"))
    seeds = {c[2] for c in calls()}
    assert len(calls()) == 7 and len(seeds) == 1 and int(seeds.pop()) >= 10**9
    (folder / "results/round-seed.txt").unlink()
    finish(start("grade", "next-round", "300"))
    assert len({c[2] for c in calls()}) == 2
    assert not list((folder / "results").glob(".seed*"))


def test_effort_is_medium_unless_set(laptop):
    start, calls, _ = laptop
    finish(start("run", "opus", "2", "60", "go/scratch"))
    finish(start("run", "opus", "2", "60", "go/scratch", "papers", EFFORT="high"))
    assert calls() == [["run", "opus", "2", "60", "go/scratch", "medium"], ["run", "opus", "2", "60", "go/scratch", "high", "papers"]]


@pytest.fixture
def box(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("box", KIT / "box/box.py")
    box = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(box)
    (tmp_path / "auth.env").write_text("ANTHROPIC_API_KEY=test\n")
    (tmp_path / "srv/out").mkdir(parents=True)
    monkeypatch.setattr(box, "KIT", KIT)
    monkeypatch.setattr(box, "GAMES", KIT / "games")
    monkeypatch.setattr(box, "SRV", tmp_path / "srv")
    monkeypatch.setattr(box, "OUT", tmp_path / "srv/out")
    monkeypatch.setattr(box, "STATE", tmp_path / "srv/state.json")
    monkeypatch.setattr(box, "CLOCK", KIT.parent / "rleval/clock.py")
    monkeypatch.setattr(box, "owned", lambda path: None)
    monkeypatch.setattr(box, "Path", lambda p: tmp_path / "auth.env" if p == "/root/auth.env" else Path(p))
    return box


def test_a_run_records_effort_and_keeps_the_whole_bot(box, monkeypatch):
    seen = []

    def agent(cmd, cwd, env, log, limit, gate=False, home=None):
        seen.append(cmd)
        (cwd / "server/net.npz").write_bytes(b"trained")
        (cwd / "build").mkdir()
        (cwd / "build/table.bin").write_bytes(b"kept too")
        (cwd / "papers").mkdir()
        (cwd / "papers/big.txt").write_text("library")
        (cwd / "CLAIM.json").write_text('{"gain": 1}')
        return 0
    monkeypatch.setattr(box, "boxed", agent)
    box.run("opus", "2", "60", "go/scratch", "medium")
    cmd = seen[0]
    assert cmd[cmd.index("--effort") + 1] == "medium"
    out = next(p for p in box.OUT.iterdir() if p.is_dir())
    info = json.loads((out / "run.json").read_text())
    assert info["effort"] == "medium" and info["ended"] == "finished" and info["bot"].startswith("bot.tar.gz")
    with tarfile.open(out / "bot.tar.gz") as t:
        names = {n.split("/", 1)[1] for n in t.getnames() if "/" in n}
        assert t.extractfile(f"{out.name}/server/net.npz").read() == b"trained"
    assert {"side.json", "server/mybot.py", "build/table.bin", "CLAIM.json"} <= names
    assert not [n for n in names if n.startswith("papers")]


def test_a_bot_that_cannot_be_saved_does_not_stop_the_run(box, tmp_path):
    assert box.save_bot(tmp_path / "missing", tmp_path / "bot.tar.gz").startswith("not saved")
    assert not (tmp_path / "bot.tar.gz").exists()
