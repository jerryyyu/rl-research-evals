"""The Catan speed referee: the same decisions, asked for in the original's own games."""
import os

import pytest

from rleval import catan_speed, speed

BOT = """
import os
class Bot:
    def choose(self, view, seat):
        {body}
def make(policy, seed=None): return Bot()
"""


def replay(tmp_path, body, plays=3):
    name = f"fake{abs(hash(body))}"
    (tmp_path / f"{name}.py").write_text(BOT.format(body=body))
    side = {"tree": str(tmp_path), "policy": "x", "factory": f"{name}:make"}
    steps = [{"action": {"type": "discard", "cards": {"ore": 1}}, "counts": i != 1, "body": speed.pickle.dumps(
        {"kind": "choose", "seat": 0, "view": Exception(), "events": []})} for i in range(plays)]
    cores = sorted(os.sched_getaffinity(0))
    speed.LIBC.prctl(36, 1, 0, 0, 0)
    return catan_speed.replay(side, 1, steps, cores[-1], set(cores), False)


def test_decisions_must_be_equal_where_they_count(tmp_path):
    good = replay(tmp_path, "return {'cards': {'ore': 1}, 'type': 'discard'}")
    assert good["wrong"] == [] and good["same"] == 3
    for body in ("return {'cards': {'ore': 2}, 'type': 'discard'}", "return None", "return 1 / 0", "os._exit(1)"):
        assert replay(tmp_path, body)["wrong"] == [0, 2]


TREE = os.environ.get("CATAN_SPEED_TREE")


@pytest.mark.skipif(not TREE, reason="set CATAN_SPEED_TREE to the built catan-speed starting folder")
def test_the_original_repeats_itself_and_one_wrong_decision_shows(tmp_path):
    side = speed.load_side(f"{TREE}/side.json")
    steady = [speed.load_side(f"{TREE}/noise/1.json")]
    (tmp_path / "odd.py").write_text(f"""
import sys
sys.path.insert(0, {TREE + '/server'!r})
import mybot
class Odd(mybot.MyBot):
    seen = 0
    def choose(self, view, seat):
        Odd.seen += 1
        action = super().choose(view, seat)
        return action if Odd.seen != 9 else {{"type": "none"}}
def make(policy, seed): return Odd(policy, seed)
""")
    odd = {"tree": str(tmp_path), "policy": "x", "factory": "odd:make"}
    row, = catan_speed.measure([1], f"{TREE}/server", side, odd, steady, 1, shared=True)
    assert row["baseline"]["wrong"] == [] and row["candidate"]["wrong"] == [8] and row["counted"] > .9 * row["plays"] > 90
