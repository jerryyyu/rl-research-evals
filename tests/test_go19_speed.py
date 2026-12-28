"""The Go speed referee: the same moves, asked for in the original's own games.

Everything runs in processes of its own, because the 9x9 and 19x19 games share the module that holds their rules.
"""
import json
import subprocess
import sys
from pathlib import Path

BOT = """
import os
class Bot:
    def choose(self, game):
        {body}
def make(policy, seed=None): return Bot()
"""


ASK = """
import json, os, pickle, sys
from rleval import go19_speed, speed
moves = [60, 300, 72]
steps = [{"move": m, "body": pickle.dumps({"kind": "choose", "moves": moves[:i]})} for i, m in enumerate(moves)]
cores = sorted(os.sched_getaffinity(0))
speed.LIBC.prctl(36, 1, 0, 0, 0)
print(json.dumps(go19_speed.replay(json.loads(sys.argv[1]), 1, steps, cores[-1], set(cores), False)))
"""


def run(*args):
    return subprocess.run([sys.executable, *args], cwd=Path(__file__).parents[1], check=True, capture_output=True, text=True).stdout


def replay(tmp_path, body):
    name = f"fake{abs(hash(body))}"  # its own file, or Python may run the last one's compiled copy
    (tmp_path / f"{name}.py").write_text(BOT.format(body=body))
    return json.loads(run("-c", ASK, json.dumps({"tree": str(tmp_path), "policy": "x", "factory": f"{name}:make"})))


def test_every_move_must_be_the_same(tmp_path):
    good = replay(tmp_path, "return [60, 300, 72][len(game.moves)]")
    assert good["wrong"] == [] and good["same"] == 3
    assert replay(tmp_path, "return [60, 300, 73][len(game.moves)]")["wrong"] == [2]
    for body in ("return None", "return 1 / 0", "os._exit(1)"):
        assert replay(tmp_path, body)["wrong"] == [0, 1, 2]


def test_a_whole_game_repeats_itself(tmp_path):
    (tmp_path / "first.py").write_text("""
class Bot:
    def choose(self, game):
        return next((p for p in range(len(game.moves) * 7 % 361, 361) if len(game.moves) < 40 and game.is_legal(p)), 361)
def make(policy, seed=None): return Bot()
""")
    side, out = tmp_path / "side.json", tmp_path / "speed.jsonl"
    side.write_text(json.dumps({"tree": str(tmp_path), "policy": "x", "factory": "first:make", "env": {}}))
    run("-m", "rleval.go19_speed", "--baseline", side, "--candidate", side, "--seed0", "1", "--games", "1", "--shared", "--out", out)
    row = json.loads(out.read_text())
    assert row["baseline"]["wrong"] == row["candidate"]["wrong"] == [] and row["counted"] == row["plays"] == 40
