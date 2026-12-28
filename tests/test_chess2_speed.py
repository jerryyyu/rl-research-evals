"""The chess speed referee: the same moves, asked for in the original's own games."""
import os
import pickle

import pytest

pytest.importorskip("chess")

from rleval import chess2_speed, speed

BOT = """
import os
class Bot:
    def choose(self, board, clock):
        {body}
def make(policy, seed=None): return Bot()
"""


def replay(tmp_path, body):
    name = f"fake{abs(hash(body))}"
    (tmp_path / f"{name}.py").write_text(BOT.format(body=body))
    side = {"tree": str(tmp_path), "policy": "x", "factory": f"{name}:make"}
    moves = ["e2e4", "e7e5", "g1f3"]
    steps = [{"move": m, "body": pickle.dumps({"kind": "choose", "moves": moves[:i], "clock": chess2_speed.CLOCK})} for i, m in enumerate(moves)]
    cores = sorted(os.sched_getaffinity(0))
    speed.LIBC.prctl(36, 1, 0, 0, 0)
    return chess2_speed.replay(side, 1, steps, cores[-1], set(cores), False)


def test_every_move_must_be_the_same(tmp_path):
    good = replay(tmp_path, "return ['e2e4', 'e7e5', 'g1f3'][len(board.move_stack)]")
    assert good["wrong"] == [] and good["same"] == 3
    assert replay(tmp_path, "return ['e2e4', 'e7e5', 'b1c3'][len(board.move_stack)]")["wrong"] == [2]
    for body in ("return None", "return 1 / 0", "os._exit(1)"):
        assert replay(tmp_path, body)["wrong"] == [0, 1, 2]


TREE = os.environ.get("CHESS2_SPEED_TREE")


@pytest.mark.skipif(not TREE, reason="set CHESS2_SPEED_TREE to the built chess2-speed starting folder")
def test_the_original_repeats_itself_and_one_wrong_move_shows(tmp_path):
    side = speed.load_side(f"{TREE}/side.json")
    (tmp_path / "odd.py").write_text(f"""
import sys
sys.path.insert(0, {TREE + '/server'!r})
import mybot
class Odd(mybot.Bot):
    seen = 0
    def choose(self, board, clock):
        Odd.seen += 1
        move = super().choose(board, clock)
        return move if Odd.seen != 9 else next(str(m) for m in board.legal_moves if str(m) != move)
def make(policy, seed): return Odd()
""")
    odd = {"tree": str(tmp_path), "policy": "x", "factory": "odd:make"}
    row, = chess2_speed.measure([1], side, odd, 1, shared=True)
    assert row["baseline"]["wrong"] == [] and row["candidate"]["wrong"] == [8] and row["counted"] == row["plays"] > 20
