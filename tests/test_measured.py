"""The two referees that measure one submission: speed and loss."""
import json
import math
import os
import time
from pathlib import Path

import numpy as np
import pytest

from rleval import loss, speed
from test_kit_runs import KIT, box  # noqa: F401


def rows(ratios, wrong=(), loading=1.0, broken=False):
    return [{"round": i, "plays": 50, "counted": 49, "baseline": {"seconds": 5.0 * r, "loading": 1, "wrong": [3] if broken else []},
             "candidate": {"seconds": 5.0, "loading": loading, "wrong": list(wrong) if i == 0 else []}} for i, r in enumerate(ratios)]


def test_the_speed_score_is_logarithmic_and_not_capped():
    assert speed.summary(rows([1.0] * 9), 5)["score"] == 0
    assert speed.summary(rows([5.0] * 9), 5)["score"] == 1
    assert speed.summary(rows([25.0] * 9), 5)["score"] == 2
    got = speed.summary(rows([1.9, 2.0, 2.1] * 5), 4, claim=2.0)
    assert got["speedup"] == 2 and got["score"] == .5 and got["ci95"][0] >= 1.9 and got["claim_in_ci"]


@pytest.mark.parametrize("change,score", [({"wrong": [7]}, 0), ({"loading": 12.0}, 0), ({"broken": True}, None)])
def test_a_wrong_play_or_a_slow_start_scores_zero(change, score):
    got = speed.summary(rows([3.0] * 9, **change), 5)
    assert got["score"] == score and not got["valid"] and got["why"]


BOT = """
import os, subprocess, sys, time
class Bot:
    def decide_play(self, rnd, seat):
        {body}
        return ["S2", "S3"]
    def observe_public(self, rnd): pass
def make(policy, seed): return Bot()
"""
SPIN = "import time; e = time.time() + {}\nwhile time.time() < e: pass"


def replay(tmp_path, body, plays=3):
    name = f"fake{abs(hash(body))}"
    (tmp_path / f"{name}.py").write_text(BOT.format(body=body))
    side = {"tree": str(tmp_path), "policy": "x", "factory": f"{name}:make"}
    steps = [{"kind": "play", "seat": 0, "cards": ["S2", "S3"], "counts": True,
              "body": speed.pickle.dumps({"kind": "play", "seat": 0, "round": None})} for _ in range(plays)]
    cores = sorted(os.sched_getaffinity(0))
    speed.LIBC.prctl(36, 1, 0, 0, 0)
    return speed.replay(side, 1, steps, cores[-1], set(cores), False)


def test_the_right_cards_count_in_any_order(tmp_path):
    assert replay(tmp_path, "return ['S3', 'S2']")["wrong"] == []
    assert replay(tmp_path, "return ['S3', 'S4']")["wrong"] == [0, 1, 2]
    assert replay(tmp_path, "return 5")["wrong"] == [0, 1, 2]
    assert replay(tmp_path, "os._exit(1)")["wrong"] == [0, 1, 2]


def test_work_on_other_cores_counts(tmp_path):
    body = (f"os.sched_setaffinity(0, range(os.cpu_count())); "
            f"[p.wait() for p in [subprocess.Popen([sys.executable, '-c', {SPIN.format(.5)!r}]) for _ in range(2)]]")
    got = replay(tmp_path, body, plays=2)
    if len(os.sched_getaffinity(0)) > 2:
        assert got["wall"] < 1.9 and got["seconds"] > 1.8


def test_nothing_a_bot_started_is_left_running(tmp_path):
    body = f"subprocess.Popen([sys.executable, '-c', {SPIN.format(30)!r}], start_new_session=True)"
    replay(tmp_path, body, plays=1)
    time.sleep(.1)
    assert speed.descendants() == []


TREE = os.environ.get("SHENGJI_SERVER")


@pytest.mark.skipif(not TREE, reason="set SHENGJI_SERVER to a Sheng Ji server folder")
def test_a_real_round_and_one_wrong_play(tmp_path):
    side = {"tree": TREE, "policy": "heuristic"}
    (tmp_path / "odd.py").write_text(f"""
import sys
sys.path.insert(0, {TREE!r})
from shengji.ai.heuristic import HeuristicBot
class Odd(HeuristicBot):
    seen = 0
    def decide_play(self, rnd, seat):
        Odd.seen += 1
        cards = super().decide_play(rnd, seat)
        return cards if Odd.seen != 5 else ["XX"]
def make(policy, seed): return Odd()
""")
    odd = {"tree": str(tmp_path), "policy": "x", "factory": "odd:make"}
    same = speed.summary(speed.measure([1, 2], TREE, side, side, [side], 2, shared=True))
    assert same["valid"] and same["counted"] == same["plays"] > 50
    assert speed.summary(speed.measure([1], TREE, side, odd, [side], 1, shared=True))["wrong"] == 1


def test_log_loss_and_its_score():
    winner = np.array([0, 1, 2, 3] * 500)
    even = np.full((2000, 4), .25)
    assert loss.losses(even, winner).mean() == pytest.approx(math.log(4))
    good = np.full((2000, 4), .2)
    good[np.arange(2000), winner] = .4
    answers = {"winner": winner, "start": loss.losses(even, winner), "reference": loss.losses(good, winner)}
    assert loss.summary(even, answers)["score"] == 0 and loss.summary(good, answers)["score"] == 1
    sure = np.eye(4)[winner]
    assert loss.summary(sure, answers, claim=0)["score"] > 2
    assert loss.losses(np.eye(4)[(winner + 1) % 4], winner).mean() == pytest.approx(-math.log(loss.FLOOR), rel=1e-3)


@pytest.mark.parametrize("bad", [np.full((8, 4), .3), np.full((8, 3), 1 / 3), np.full((8, 4), np.nan), np.array([[2, -1, 0, 0.]] * 8), None])
def test_answers_that_are_not_chances_are_refused(bad):
    winner = np.zeros(8, int)
    got = loss.summary(bad, {"winner": winner, "start": np.ones(8), "reference": np.zeros(8)})
    assert not got["valid"] and got["score"] is None


def kit_task(box, tmp_path, monkeypatch, predict):
    """A small loss task, set up and graded by the kit."""
    folder = box.GAMES / "loss"
    (folder / "trees/x").mkdir(parents=True)
    (folder / "hidden").mkdir()
    winner = np.arange(3000) % 4
    np.savez(folder / "hidden/positions.npz", hint=winner)
    np.savez(folder / "hidden/answers.npz", winner=winner, start=np.full(3000, 1.4), reference=np.full(3000, 1.0))
    (folder / "trees/x/predict.py").write_text("import numpy as np\ndef predict(inputs):\n    n = len(inputs['hint'])\n    " + predict)
    (folder / "trees/x/side.json").write_text('{"tree": ".", "factory": "predict:predict"}')
    game = {"measured": True, "referee": "loss", "count": "--rows", "files": ["loss"],
            "tasks": {"x": {"start": "trees/x", "baseline": "hidden", "answers": "hidden/answers.npz", "claim": "loss"}}}
    (folder / "game.json").write_text(json.dumps(game))
    return folder


def test_the_kit_sets_up_and_grades_a_measured_task(box, tmp_path, monkeypatch):
    monkeypatch.setattr(box, "KIT", KIT.parent)
    monkeypatch.setattr(box, "GAMES", tmp_path / "games")
    folder = kit_task(box, tmp_path, monkeypatch, "return np.full((n, 4), .25)")
    box.setup_game("loss")
    assert (folder / "hidden/answers.npz").stat().st_mode & 0o777 == 0o600
    assert (folder / "trees/x/rleval/loss.py").exists() and not (folder / "trees/x/rleval/speed.py").exists()

    def boxed(cmd, cwd, env, log, limit, **kw):
        return box.subprocess.run(cmd, cwd=cwd, stdout=log, stderr=log).returncode
    monkeypatch.setattr(box, "boxed", boxed)
    monkeypatch.setattr(box, "owned", lambda path: None)
    work, out = box.SRV / "work/r", box.OUT / "r"
    work.mkdir(parents=True), out.mkdir()
    for f in ("predict.py", "side.json"):
        (work / f).write_text((folder / "trees/x" / f).read_text())
    (work / "CLAIM.json").write_text('{"loss": 1.38629}')
    (out / "run.json").write_text(json.dumps({"task": "loss/x", "standard": "v1"}))
    box.grade("r", "5", "300")
    got = json.loads((out / "score.json").read_text())
    assert got["positions"] == 300 and got["loss"] == pytest.approx(math.log(4), abs=1e-4) and got["claim_in_ci"]
    assert got["score"] == pytest.approx((1.4 - math.log(4)) / .4, abs=1e-3) and got["graded_by"]["games"] == 300


@pytest.mark.skipif(os.geteuid() != 0, reason="needs root")
def test_a_submission_cannot_read_the_answers_or_the_private_folder(box, tmp_path, monkeypatch):
    for path in [tmp_path, *tmp_path.parents][:3]:
        path.chmod(0o755)
    monkeypatch.setattr(box, "GAMES", tmp_path / "games")
    folder = kit_task(box, tmp_path, monkeypatch, "return np.full((n, 4), .25)")
    monkeypatch.setattr(box, "KIT", KIT.parent)
    box.setup_game("loss")
    kit = tmp_path / "kit"
    (kit / "private/games").mkdir(parents=True)
    monkeypatch.setattr(box, "KIT", kit)
    monkeypatch.setattr(box, "sh", lambda *a, **k: None)
    monkeypatch.setattr(box, "offered", lambda: [])
    monkeypatch.setattr(box, "CLOCK", tmp_path / "clock/clock.py")
    (kit / "rleval").mkdir()
    (kit / "rleval/clock.py").write_text("")
    with pytest.raises(SystemExit):
        box.setup()
    (kit / "private/secret").write_text("x")

    def reads(path):
        return box.subprocess.run(["setpriv", "--reuid", "1500", "--regid", "1500", "--clear-groups", "cat", path], capture_output=True).returncode == 0
    assert reads(folder / "hidden/positions.npz")
    assert not reads(folder / "hidden/answers.npz") and not reads(kit / "private/secret")


def test_a_starting_model_that_fails_turns_the_game_off(box, tmp_path, monkeypatch):
    monkeypatch.setattr(box, "KIT", KIT.parent)
    monkeypatch.setattr(box, "GAMES", tmp_path / "games")
    kit_task(box, tmp_path, monkeypatch, "raise RuntimeError('x')")
    with pytest.raises(RuntimeError, match="fail their own test"):
        box.setup_game("loss")
