"""Teams of agents, and targets the kit checks itself. Stand-ins for the agents and the matches."""
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time

import pytest

from test_kit_codex import codex, login, session  # noqa: F401
from test_kit_runs import KIT, box, finish, laptop  # noqa: F401

sys.path.insert(0, str(KIT / "box"))
import crew  # noqa: E402

TARGET = {"say": "win a lot.", "minutes": "5 minutes", "matches": [{"opponent": "ladder/a.json", "above": .25, "look": 10, "games": 40},
                                                                  {"opponent": "@b/side.json", "above": .25, "look": 10, "games": 40}]}


def score(mean, wide=.05):
    return {"mean": mean, "ci95": [mean - wide, mean + wide], "faults": {"candidate": 0, "baseline": 0}}


def played(*scores):
    """What check() played, and what it made of it."""
    left, games = list(scores), []

    def play(match, n, label):
        games.append((match["opponent"], n))
        s = left.pop(0)
        if isinstance(s, BaseException):
            raise s
        return score(s)
    return crew.check(TARGET, play), games


def test_a_check_needs_the_whole_range_past_the_target_against_every_opponent():
    result, games = played(.4, .31, .4, .31)
    assert result["passed"] and games == [("ladder/a.json", 10), ("ladder/a.json", 40), ("@b/side.json", 10), ("@b/side.json", 40)]
    assert not played(.4, .29)[0]["passed"]  # past it on average, but not clearly
    result, games = played(.1)
    assert not result["passed"] and len(games) == 1  # a hopeless bot costs one short match
    assert not played(.4, .4, .4, .2)[0]["passed"]
    for broken in (SystemExit(1), ValueError("x")):
        result, _ = played(.4, broken)
        assert not result["passed"] and result["error"]


@pytest.fixture
def aimed(box, monkeypatch, tmp_path):
    """A box with a target for go/scratch, whose matches return the scores given."""
    monkeypatch.setattr(box, "TARGETS", tmp_path / "targets")
    (tmp_path / "targets").mkdir()
    (tmp_path / "targets/targets.json").write_text(json.dumps({"go/scratch": TARGET}))
    monkeypatch.setattr(crew, "GAP", 0)
    scores, seeds = [], []

    def duel(task, candidate, baseline, seed, games, out, args=None, apart=False):
        assert apart and candidate.exists()
        seeds.append(seed)
        return score(scores.pop(0))
    monkeypatch.setattr(box, "duel", duel)
    return box, scores, seeds


def claims(prompts, stop_after=99, result="time up"):
    """An agent that improves its bot a little and claims, every turn."""
    def agent(cmd, cwd, env, log, limit, gate=False, home=None):
        prompts.append(cmd[2])
        n = len(prompts)
        (cwd / "server/net.txt").write_text(f"net {n}")
        if n > stop_after:
            return result
        (cwd / "CLAIM.json").write_text(json.dumps({"gain": n}))
        return 0
    return agent


def info_of(box):
    out = next(p for p in box.OUT.iterdir() if p.is_dir())
    return out, json.loads((out / "run.json").read_text())


def test_a_run_goes_on_until_the_target_is_reached(aimed, monkeypatch):
    box, scores, seeds = aimed
    prompts = []
    scores += [.1, .3, .27, .4, .4, .4, .4]
    monkeypatch.setattr(box, "boxed", claims(prompts))
    box.run("opus", "2", "25", "go/scratch", "medium", "target")
    out, info = info_of(box)
    assert info["ended"] == "target reached" and info["target_reached"] and info["standard"] is None and info["claimed"]
    assert [c["passed"] for c in info["checks"]] == [False, False, True] and len(prompts) == 3
    assert "win a lot." in prompts[0] and "Not there yet" in prompts[1]
    assert "When to finish" not in prompts[0]  # a target already keeps it going, and it may claim early
    assert "0.1" not in prompts[1] and "ci95" not in prompts[1] and "ladder" not in "".join(prompts)  # it learns pass or not, nothing else
    assert len(set(seeds)) == len(seeds) and "-target-" in info["name"]


def test_cut_off_without_a_new_claim_the_last_claimed_bot_counts(aimed, monkeypatch):
    box, scores, _ = aimed
    scores += [.1, .1]
    monkeypatch.setattr(box, "boxed", claims([], stop_after=2))
    name = box.run("opus", "2", "25", "go/scratch", "medium", "target")
    out, info = info_of(box)
    assert info["ended"] == "time up" and info["claimed"] and json.loads((out / "CLAIM.json").read_text()) == {"gain": 2}
    assert (box.SRV / "work" / name / "server/net.txt").read_text() == "net 2"


def test_a_check_waits_for_the_gap(aimed, monkeypatch):
    box, scores, _ = aimed
    scores += [.1]
    prompts = []
    monkeypatch.setattr(crew, "GAP", 1800)
    monkeypatch.setattr(box, "boxed", claims(prompts, stop_after=2))
    box.run("opus", "2", "25", "go/scratch", "medium", "target")
    assert len(info_of(box)[1]["checks"]) == 1 and "next is possible in 30 minutes" in prompts[2]


def test_a_late_claim_is_final(aimed, monkeypatch):
    box, _, _ = aimed
    monkeypatch.setattr(box, "boxed", claims([]))
    box.run("opus", "15m", "25", "go/scratch", "medium", "target")
    assert info_of(box)[1]["ended"] == "finished" and not info_of(box)[1]["checks"]


def test_a_bot_that_cannot_be_checked_is_told_so(aimed, monkeypatch):
    box, scores, _ = aimed
    prompts = []
    agent = claims(prompts, stop_after=1)
    monkeypatch.setattr(box, "boxed", agent)
    monkeypatch.setattr(box, "duel", lambda *a, **k: (_ for _ in ()).throw(SystemExit(1)))
    box.run("opus", "2", "25", "go/scratch", "medium", "target")
    assert "could not be checked" in prompts[1] and info_of(box)[1]["checks"][0]["error"]


@pytest.fixture
def team(box, monkeypatch, login):
    monkeypatch.setattr(box, "sh", lambda *a, **k: None)
    return box


def test_a_team_shares_a_folder_a_cap_and_a_clock(team, monkeypatch, login):
    seen, all_in, lock = {}, threading.Barrier(5, timeout=20), threading.Lock()

    def agent(cmd, cwd, env, log, limit, gate=False, home=None, watch=None, team=None, procs=None):
        if cmd[0] == "agent-bus":
            assert team and home
            return 0
        me = int(cmd[-1].split("You are agent")[1][0])
        with lock:
            seen[me] = (cwd, home, team, env["EVAL_ENDS"], cmd[-1], procs)
        print(json.dumps({"type": "thread.started", "thread_id": f"t{me}"}), file=log, flush=True)
        session(home, 200_000)
        all_in.wait()  # they really do run at the same time
        if me == 1:
            time.sleep(.2)
            (cwd / "CLAIM.json").write_text('{"gain": 1}')
            return 0
        while not (why := watch()):
            time.sleep(.05)
        return why
    monkeypatch.setattr(team, "boxed", agent)
    team.run("gpt-6.2-sol", "2", "25", "go/scratch", "medium", "team=5")
    out, info = info_of(team)
    assert sorted(seen) == [1, 2, 3, 4, 5]
    assert len({v[0] for v in seen.values()}) == len({v[1] for v in seen.values()}) == 5 and len({v[2] for v in seen.values()}) == 1
    assert len({v[3] for v in seen.values()}) == 1 and seen[1][5] is None and seen[2][5] is not None
    assert "You lead" in seen[1][4] and "agent1 leads" in seen[3][4] and "for the whole team" in seen[2][4]
    assert info["ended"] == "finished" and info["standard"] is None and [a["ended"] for a in info["team"]] == ["finished"] + ["the run ended"] * 4
    assert info["tokens"]["input_tokens"] == 1_000_000 and info["spent_usd"] == pytest.approx(2.0)
    assert (out / "agent-5.jsonl").exists() and (out / "team.tar.gz").exists()
    assert not list(team.SRV.rglob("auth.json")) and json.loads(login.read_text())["tokens"]


def test_the_cap_is_for_the_whole_team(team, monkeypatch):
    def agent(cmd, cwd, env, log, limit, gate=False, home=None, watch=None, team=None, procs=None):
        if cmd[0] == "agent-bus":
            return 0
        print(json.dumps({"type": "thread.started", "thread_id": "t"}), file=log, flush=True)
        session(home, *range(200_000, 1_000_001, 200_000))  # $2 each, and the cap is $5
        while not (why := watch()):
            time.sleep(.05)
        return why
    monkeypatch.setattr(team, "boxed", agent)
    team.run("gpt-6.2-sol", "2", "5", "go/scratch", "medium", "team=3")
    info = info_of(team)[1]
    assert info["ended"] == "budget spent" and info["spent_usd"] == pytest.approx(6.0)


def test_an_older_copy_of_the_login_does_not_replace_a_renewed_one(login, tmp_path):
    def text(day, token):
        return json.dumps({"OPENAI_API_KEY": None, "last_refresh": f"2026-12-{day}T00:00:00Z", "tokens": {"access_token": token * 50}})
    folder = tmp_path / "h/home/.codex"
    folder.mkdir(parents=True)
    login.write_text(text(30, "n"))
    for day, token, kept in ((29, "o", "n"), (31, "z", "z")):
        (folder / "auth.json").write_text(text(day, token))
        codex.take_back(tmp_path / "h")
        assert json.loads(login.read_text())["tokens"]["access_token"][0] == kept and not (folder / "auth.json").exists()


def test_words_after_the_effort(box):
    assert box.extras([]) == (False, 1, False) and box.extras(["papers", "team=5", "target"]) == (True, 5, True)
    for bad in ("team=0", "team=9", "team=", "paper"):
        with pytest.raises(SystemExit):
            box.extras([bad])


def test_team_and_target_are_sent_to_the_machine(laptop):
    start, calls, _ = laptop
    finish(start("run", "gpt-6.3-astra", "4", "60", "go/scratch", TEAM="5", TARGET="1"))
    finish(start("run", "opus", "4", "60", "go/scratch", "papers", TARGET="1"))
    finish(start("run", "opus", "4", "60", "go/scratch"))
    assert [c[6:] for c in calls()] == [["team=5", "target"], ["papers", "target"], []]


def test_quiet_stops_everything_below_and_starts_it_again(tmp_path):
    beat = tmp_path / "beat"
    proc = subprocess.Popen(["sh", "-c", f"(while :; do echo x >> {beat}; sleep .05; done) & wait"], start_new_session=True)
    try:
        time.sleep(.5)
        with crew.Quiet([proc], every=.1):
            time.sleep(.3)
            size = beat.stat().st_size
            time.sleep(.5)
            assert beat.stat().st_size == size
        time.sleep(.5)
        assert beat.stat().st_size > size
    finally:
        crew.signal_all([proc], signal.SIGKILL)
        proc.wait()


@pytest.mark.skipif(os.geteuid() != 0 or not shutil.which("unshare"), reason="needs root, to make a real box")
def test_nothing_survives_a_box_that_is_cut_off(box, tmp_path):
    procs, mark = [], f"{time.time() % 1000 + 5000:.4f}"
    with open(tmp_path / "log", "w") as log:
        assert box.boxed(["sh", "-c", f"sleep {mark} & sleep {mark}"], "/", box.clean_env(), log, 1.5, procs=procs) == "time up"
    time.sleep(.3)
    alive = [p for p in map(int, filter(str.isdigit, os.listdir("/proc"))) if mark in command_of(p)]
    assert len(procs) == 1 and not alive


def command_of(pid):
    try:
        with open(f"/proc/{pid}/cmdline") as f:  # empty once it is dead
            return f.read()
    except OSError:
        return ""


@pytest.mark.parametrize("hours,last", [("8", 20), ("2", 12), ("5m", 1)])
def test_every_other_run_is_told_to_use_all_its_time(box, monkeypatch, hours, last):
    prompts = []
    monkeypatch.setattr(box, "boxed", claims(prompts))
    box.run("opus", hours, "25", "go/scratch", "medium")
    assert "use all of your time" in prompts[0] and f"in the last {last} minutes" in prompts[0]
    assert info_of(box)[1]["told_to_use_all_time"]


def test_sheng_ji_bots_are_told_to_play_with_people(box):
    games = {p.parent.name: json.loads(p.read_text()) for p in (KIT / "games").glob("*/game.json")}
    told = {name for name, game in games.items() if box.people_note(game)}
    assert told == {"shengji", "shengji-rl"}  # not the speed tasks, which must keep the original's cards
