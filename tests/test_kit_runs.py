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


def test_the_saved_bot_leaves_out_bulk_training_data(box, tmp_path):
    work = tmp_path / "run"
    for name, size in {"server/net.bin": 600, "side.json": 10, "train.py": 20, "data/games.bin": 5000, "papers/x": 1, "server/__pycache__/a.pyc": 1}.items():
        (work / name).parent.mkdir(parents=True, exist_ok=True)
        (work / name).write_bytes(b"x" * size)
    note = box.save_bot(work, tmp_path / "bot.tar.gz", limit=1000)
    with tarfile.open(tmp_path / "bot.tar.gz") as t:
        assert set(t.getnames()) == {"run", "run/server/net.bin", "run/side.json", "run/train.py"}
    assert "left out 1 large files" in note
    assert "left out" not in box.save_bot(work, tmp_path / "all.tar.gz")


def test_setup_prepares_only_the_games_named(box, tmp_path, monkeypatch):
    games, done = tmp_path / "games", []
    for name in ("go", "chess"):
        (games / name).mkdir(parents=True)
    (tmp_path / "rleval").mkdir()
    (tmp_path / "rleval/clock.py").write_text("")
    monkeypatch.setattr(box, "KIT", tmp_path)
    monkeypatch.setattr(box, "GAMES", games)
    monkeypatch.setattr(box, "CLOCK", tmp_path / "clock/clock.py")
    monkeypatch.setattr(box, "sh", lambda *a, **k: None)
    monkeypatch.setattr(box, "state", lambda **k: None)
    monkeypatch.setattr(box, "offered", lambda: [f"{p.name}/scratch" for p in games.iterdir()])
    monkeypatch.setattr(box, "mark", lambda name: None)
    monkeypatch.setattr(box, "setup_game", done.append)
    with pytest.raises(SystemExit, match="chess, go"):
        box.setup("poker")
    assert not done
    box.setup("go")
    assert done == ["go"] and not (games / "chess").exists()


def scored(mean, mine, theirs):
    return {"mean": mean, "ci95": [mean - .01, mean + .01], "faults": {}, "candidate_ms_per_move": mine, "baseline_ms_per_move": theirs}


@pytest.mark.parametrize("ms,kept", [(3.6, True), (6.0, False)])
def test_the_ladder_ends_with_an_equal_time_match(box, monkeypatch, tmp_path, ms, kept):
    folder = tmp_path / "game"
    (folder / "ladder").mkdir(parents=True)
    for name in ("1-weak", "2-strong", "3-best"):
        (folder / f"ladder/{name}.json").write_text("{}")
    monkeypatch.setattr(box, "load", lambda task: (folder, {}, {"ladder": "ladder", "equal_time": True}))
    calls = []

    def duel(task, candidate, side, seed, deals, out, claim=None, extra=()):
        calls.append((side.stem, tuple(extra)))
        return scored(.1, ms, 3.0) if extra else scored(-.5 if side.stem == "3-best" else .5, 200.0, 3.0)
    monkeypatch.setattr(box, "duel", duel)
    box.ladder("x/scratch", "side.json", 1, 300, tmp_path, None)
    assert calls == [("1-weak", ()), ("2-strong", ()), ("3-best", ()), ("2-strong", ("--pace", 0.003))]
    result = json.loads((tmp_path / "score.json").read_text())
    assert result["highest_beaten"] == "2-strong" and result["stopped_after"] == "3-best"
    assert result["equal_time"]["mean"] == .1 and result["equal_time"]["kept_pace"] is kept


def test_a_finished_bot_can_become_an_opponent(tmp_path):
    kit, bot = tmp_path / "kit", tmp_path / "run-1"
    (kit / "games/catan").mkdir(parents=True)
    shutil.copy2(KIT / "add-opponent.py", kit)
    shutil.copy2(KIT / "games/catan/game.json", kit / "games/catan")
    private = kit / "private/games/catan"
    (private / "ladder").mkdir(parents=True)
    (tmp_path / "trees/old").mkdir(parents=True)
    (tmp_path / "trees/old/a.py").write_text("a")
    with tarfile.open(private / "trees.tar.gz", "w:gz") as t:
        t.add(tmp_path / "trees", "trees")
    (bot / "server").mkdir(parents=True)
    (bot / "server/net.npz").write_bytes(b"trained")
    (bot / "notes").mkdir()
    (bot / "notes/games.jsonl").write_text("data")
    (bot / "side.json").write_text('{"tree": "server", "policy": "p", "factory": "mybot:make_bot"}')
    with tarfile.open(tmp_path / "bot.tar.gz", "w:gz") as t:
        t.add(bot, "run-1")

    def add(name):
        return subprocess.run(["python3", str(kit / "add-opponent.py"), "catan", str(tmp_path / "bot.tar.gz"), name], capture_output=True, text=True)
    first = add("6-agent")
    assert first.returncode == 0, first.stderr
    side = json.loads((private / "ladder/6-agent.json").read_text())
    assert side == {"tree": "../trees/opponents/6-agent", "policy": "p", "factory": "mybot:make_bot"}
    with tarfile.open(private / "trees.tar.gz") as t:
        names = set(t.getnames())
    assert {"trees/old/a.py", "trees/opponents/6-agent/net.npz"} <= names and not [n for n in names if "games.jsonl" in n]
    assert add("6-agent").returncode != 0 and add("../x").returncode != 0
