"""One set of rules per game: the settings, the final test and the record of both."""
import json
from pathlib import Path

import pytest

from test_kit_runs import KIT, box, finish, laptop  # noqa: F401

STANDARD = json.loads((KIT / "box/standard.json").read_text())


def test_the_standard_covers_every_task():
    tasks = {f"{p.parent.name}/{t}" for p in (KIT / "games").glob("*/game.json") for t in json.loads(p.read_text())["tasks"]}
    assert set(STANDARD["games"]) == tasks
    for p in (KIT / "games").glob("*/game.json"):  # every bot ends up with one number that all its game's bots have
        game = json.loads(p.read_text())
        assert game.get("measured") or "test" in game or all("ratings" in t for t in game["tasks"].values())


def test_one_command_applies_the_standard(laptop):
    start, calls, _ = laptop
    finish(start("standard", "opus", "go/scratch"))
    finish(start("standard", "opus", "go/scratch", "papers", EFFORT="high"))
    finish(start("grade", "go-scratch-opus-1", ))
    got = calls()
    assert got[:2] == [["standard", "opus", "go/scratch"], ["standard", "opus", "go/scratch", "papers"]]
    assert got[2][:2] == ["grade", "go-scratch-opus-1"] and got[2][3] == "standard"


def test_a_game_can_keep_its_own_seed(laptop):
    start, calls, folder = laptop
    (folder / "results").mkdir()
    (folder / "results/seed-shengji.txt").write_text("1234567890\n")
    finish(start("grade", "shengji-scratch-opus-1"))
    finish(start("grade", "shengji-improve-opus-1", "300"))
    finish(start("grade", "catan-scratch-opus-1"))
    seeds = [c[2] for c in calls()]
    assert seeds[:2] == ["1234567890"] * 2 and seeds[2] != seeds[0]


@pytest.mark.parametrize("change,name", [({}, "v1"), ({"hours": "6"}, None), ({"budget": "20"}, None), ({"effort": "high"}, None)])
def test_only_runs_under_the_rules_count_as_standard(box, monkeypatch, change, name):
    monkeypatch.setattr(box.os, "cpu_count", lambda: 16)
    assert box.follows(**{"hours": "2", "budget": "25", "effort": "medium", **change}) == name
    monkeypatch.setattr(box.os, "cpu_count", lambda: 8)
    assert box.follows("2", "25", "medium") is None


def test_standard_fills_in_the_settings_and_needs_the_right_machine(box, monkeypatch):
    started = []
    monkeypatch.setattr(box, "offered", lambda: ["go/scratch"])
    monkeypatch.setattr(box.subprocess, "Popen", lambda cmd, **kw: started.append(cmd[2:]))
    monkeypatch.setattr(box.sys, "argv", ["box.py", "standard", "opus", "go/scratch"])
    monkeypatch.setattr(box.os, "cpu_count", lambda: 16)
    box.main()
    assert started == [["_standard", "opus", "2", "25", "go/scratch", "medium"]]
    monkeypatch.setattr(box.os, "cpu_count", lambda: 8)
    with pytest.raises(SystemExit, match="16 CPUs"):
        box.main()


def match(mean):
    return {"mean": mean, "ci95": [mean - .01, mean + .01], "faults": {}, "candidate_ms_per_move": 5.0, "baseline_ms_per_move": 3.0}


def graded(box, monkeypatch, task, deals, lose_to=None):
    """Grade a finished run with a stand-in match. Returns its score and the matches played."""
    monkeypatch.setattr(box.os, "cpu_count", lambda: 16)
    game = json.loads((KIT / f"games/{task.split('/')[0]}/game.json").read_text())
    folder = box.SRV / "game"
    (folder / "ladder").mkdir(parents=True)
    for name in ("1-random", "5-release45", "6-goodsettler"):
        (folder / f"ladder/{name}.json").write_text("{}")
    monkeypatch.setattr(box, "load", lambda t: (folder, game, game["tasks"][t.split("/")[1]]))
    played = []

    def duel(task, candidate, side, seed, deals, out, claim=None, extra=(), args=None):
        played.append((Path(side).stem, seed, deals, tuple(extra), args))
        result = match(-.5 if Path(side).stem == lose_to else .5)
        out.mkdir(parents=True, exist_ok=True)
        (out / "score.json").write_text(json.dumps(result))
        return result
    monkeypatch.setattr(box, "duel", duel)
    (box.OUT / "r").mkdir()
    (box.OUT / "r/run.json").write_text(json.dumps({"task": task, "standard": "v1"}))
    (box.SRV / "graders.json").write_text(json.dumps({task.split("/")[0]: "abc"}))
    box.grade("r", "77", deals)
    return json.loads((box.OUT / "r/score.json").read_text()), played


def test_a_from_scratch_sheng_ji_bot_ends_on_the_improve_match(box, monkeypatch):
    score, played = graded(box, monkeypatch, "shengji/scratch", "standard")
    assert played[-1] == ("side", "77", 1000, ("--pace", "1"), ())
    assert score["test"]["opponent"] == "trees/release45/side.json" and score["test"]["games"] == 1000
    assert score["graded_by"] == {"standard": "v1", "games": 300, "cpus": 16, "grader": "abc"}


def test_an_improved_bot_does_not_play_the_same_match_twice(box, monkeypatch):
    score, played = graded(box, monkeypatch, "shengji/improve", "standard")
    assert [p[3] for p in played] == [(), ("--pace", .003)]
    assert score["test"]["mean"] == score["mean"] == .5 and score["test"]["games"] == 1000


@pytest.mark.parametrize("lose_to,extra_match", [(None, False), ("1-random", True)])
def test_every_catan_bot_meets_the_top_opponent(box, monkeypatch, lose_to, extra_match):
    score, played = graded(box, monkeypatch, "catan/scratch", "standard", lose_to)
    assert (played[-1] == ("6-goodsettler", "77", 300, (), ())) is extra_match
    assert score["test"]["opponent"] == "ladder/6-goodsettler.json" and score["test"]["games"] == 300


def test_a_short_grade_is_not_standard(box, monkeypatch):
    score, played = graded(box, monkeypatch, "shengji/scratch", "30")
    assert score["graded_by"]["standard"] is None and {p[2] for p in played} == {30}


def test_the_fingerprint_follows_the_grader(box, monkeypatch, tmp_path):
    import shutil
    kit = tmp_path / "kit"
    shutil.copytree(KIT.parent / "rleval", kit / "rleval")
    shutil.copytree(KIT / "games/go", kit / "games/go", ignore=shutil.ignore_patterns("engines"))
    monkeypatch.setattr(box, "KIT", kit)
    monkeypatch.setattr(box, "GAMES", kit / "games")
    marks = box.SRV / "graders.json"

    def marked():
        marks.unlink(missing_ok=True)
        box.mark("go")
        return json.loads(marks.read_text())["go"]
    first = marked()
    (kit / "rleval/forecast.py").write_text("# not part of go")
    assert marked() == first
    (kit / "games/go/built.so").write_text("x")
    box.mark("go")  # a second setup keeps the first mark
    assert json.loads(marks.read_text())["go"] == first
    assert marked() != first


@pytest.mark.parametrize("given,hours,told", [("5m", 5 / 60, "5 minutes"), ("10m", 10 / 60, "10 minutes"), ("30m", 0.5, "30 minutes"),
                                              ("60m", 1, "1 hour"), ("1", 1, "1 hour"), ("2", 2, "2 hours"), ("8", 8, "8 hours")])
def test_time_limits_can_be_minutes(box, given, hours, told):
    assert box.limit(given) == pytest.approx(hours)
    assert box.spoken(box.limit(given)) == told


@pytest.mark.parametrize("given", ["0", "0m", "25", "-1"])
def test_silly_time_limits_are_refused(box, given):
    with pytest.raises(SystemExit):
        box.limit(given)
