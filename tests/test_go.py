import json
import random
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "rleval"))
from go9 import BLACK, PASS, WHITE, Game  # noqa: E402
from rleval import elo, go_match  # noqa: E402


def at(row, column):
    return row * 9 + column


def play(*moves):
    game = Game()
    for move in moves:
        game.play(move)
    return game


def test_capture_and_ko():
    game = play(at(4, 3), at(4, 4), at(3, 4), at(3, 5), at(5, 4), at(5, 5), at(0, 0), at(4, 6), at(4, 5))
    assert game.board[at(4, 4)] == 0  # black captured one stone
    assert not game.is_legal(at(4, 4))  # white may not take back at once
    game.play(at(8, 8))
    game.play(at(8, 0))
    assert game.is_legal(at(4, 4))


def test_suicide_is_illegal():
    assert not play(at(0, 1), at(8, 8), at(1, 0)).is_legal(at(0, 0))


def test_score():
    assert Game().score() == -7
    assert play(at(4, 4)).score() == 81 - 7
    assert play(at(4, 4), at(0, 0)).score() == -7


def test_game_ends_on_two_passes_or_the_move_limit():
    game = play(PASS, PASS)
    assert game.over
    with pytest.raises(ValueError):
        game.play(0)
    game = Game()
    game.moves = [0, PASS] * 125
    assert game.over


def side(tmp_path, body, name):
    tree = tmp_path / name
    tree.mkdir()
    (tree / "bot.py").write_text("import time\nfrom go9 import PASS\nclass B:\n    def __init__(s): pass\n"
                                 f"    def choose(s, game):\n        {body}\ndef make(name, seed=0): return B()\n")
    path = tmp_path / f"{name}.json"
    path.write_text(json.dumps({"tree": name, "policy": "x", "factory": "bot:make"}))
    return path


def match(tmp_path, candidate, pairs=2):
    random_side = tmp_path / "random.json"
    random_side.write_text(json.dumps({"tree": str(ROOT / "rleval"), "policy": "x", "factory": "go_random_bot:make_bot"}))
    out = tmp_path / "o.jsonl"
    subprocess.run([sys.executable, "-m", "rleval.go_match", "--baseline", str(random_side), "--candidate", str(candidate),
                    "--seed0", "5", "--pairs", str(pairs), "--out", str(out)], cwd=ROOT, check=True, capture_output=True)
    return [json.loads(line) for line in out.read_text().splitlines()]


def test_faults_are_counted_and_play_goes_on(tmp_path):
    rows = match(tmp_path, side(tmp_path, "return 0", "stuck"))
    assert all(r["faults"]["candidate"] > 0 and r["faults"]["baseline"] == 0 for r in rows)


def test_a_slow_bot_forfeits_moves(tmp_path):
    body = "time.sleep(3 if len(game.moves) == 2 else 0); return PASS"
    row = match(tmp_path, side(tmp_path, body, "slow"), pairs=1)[0]
    assert row["faults"]["candidate"] >= 1 and row["slowest"]["candidate"] < 2.5


def test_a_bot_cannot_change_the_game(tmp_path):
    body = "game.board[:] = [game.to_play] * 81; game.moves.clear(); return PASS"
    assert all(r["faults"]["candidate"] == 0 for r in match(tmp_path, side(tmp_path, body, "vandal")))


def test_pairs_share_an_opening(tmp_path):
    for row in match(tmp_path, side(tmp_path, "return PASS", "passer")):
        assert row["moves"][0][:2] == row["moves"][1][:2]


def test_elo_recovers_a_rating():
    rng = random.Random(0)
    truth = 700
    games = {o: [[float(rng.random() < elo.expected(truth, o)) for _ in range(2)] for _ in range(400)] for o in (0, 500, 900)}
    out = elo.summarize(games, reps=200)
    assert out["ci95"][0] <= truth <= out["ci95"][1] and out["limit"] is None
    assert elo.summarize({0: [[1.0, 1.0]] * 5}, reps=20)["limit"] == "above the top opponent"
