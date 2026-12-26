import json
import subprocess
import sys
from pathlib import Path

import pytest

chess = pytest.importorskip("chess")
from rleval import chess_match  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def test_start_positions_are_shuffled_mirrored_and_without_castling():
    starts = {chess_match.start_position(n) for n in range(960)}
    assert len(starts) == 960
    for fen in starts:
        board = chess.Board(fen)
        assert not board.castling_rights and board.is_valid()
        assert fen.split("/")[0].upper() == fen.split("/")[7].split()[0]


@pytest.mark.parametrize("fen,moves,points", [
    ("7k/5Q2/6K1/8/8/8/8/8 w - - 0 1", ["f7g7"], 1.0),
    ("7K/5q2/6k1/8/8/8/8/8 b - - 0 1", ["f7g7"], 0.0),
    ("7k/8/6K1/5Q2/8/8/8/8 w - - 0 1", ["f5f7"], 0.5),  # stalemate
    ("7k/8/8/8/8/8/8/K6R w - - 99 80", ["a1a2"], 0.5),  # 50 moves
    ("7k/8/8/8/8/8/8/K6R w - - 0 1", [], None),
    ("7k/8/8/8/8/8/8/K1R5 w - - 0 1", ["a1a2", "h8g8", "a2a1", "g8h8"] * 2, 0.5)])
def test_result(fen, moves, points):
    board = chess.Board(fen)
    for move in moves:
        board.push_uci(move)
    assert chess_match.result(board) == points


def match(tmp_path, body):
    tree = tmp_path / "bot"
    tree.mkdir()
    (tree / "bot.py").write_text("import time\nclass B:\n    def __init__(s): pass\n"
                                 f"    def choose(s, board):\n        {body}\ndef make(name, seed=0): return B()\n")
    side, rival, out = tmp_path / "side.json", tmp_path / "random.json", tmp_path / "o.jsonl"
    side.write_text(json.dumps({"tree": "bot", "policy": "x", "factory": "bot:make"}))
    rival.write_text(json.dumps({"tree": str(ROOT / "rleval"), "policy": "x", "factory": "chess_random_bot:make_bot"}))
    subprocess.run([sys.executable, "-m", "rleval.chess_match", "--baseline", str(rival), "--candidate", str(side),
                    "--seed0", "5", "--pairs", "1", "--out", str(out)], cwd=ROOT, check=True, capture_output=True)
    return json.loads(out.read_text())


@pytest.mark.parametrize("body", ["return 'e9e9'", "return None", "raise ValueError"])
def test_bad_moves_are_faults_and_play_goes_on(tmp_path, body):
    row = match(tmp_path, body)
    assert row["faults"]["candidate"] > 0 and row["faults"]["baseline"] == 0


def test_a_slow_bot_forfeits_the_move(tmp_path):
    row = match(tmp_path, "time.sleep(3 if len(board.move_stack) < 2 else 0); return next(iter(board.legal_moves))")
    assert row["faults"]["candidate"] >= 1 and row["slowest"]["candidate"] < 2.5


def test_a_bot_cannot_change_the_game(tmp_path):
    row = match(tmp_path, "m = next(iter(board.legal_moves)); board.clear(); return m")
    assert row["faults"]["candidate"] == 0
