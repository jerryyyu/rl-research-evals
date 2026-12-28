import json
import subprocess
import sys
from pathlib import Path

import pytest

chess = pytest.importorskip("chess")
from rleval import chess2_match  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def test_openings_are_fair_starts_with_castling():
    for seed in range(40):
        board = chess.Board()
        first = chess2_match.opening(seed)
        assert first == chess2_match.opening(seed) and len(first) == chess2_match.OPENING
        for move in first:
            board.push_uci(move)
        assert len(board.piece_map()) == 32 and board.turn == chess.WHITE and not board.is_check()
    assert len({tuple(chess2_match.opening(s)) for s in range(40)}) > 35


@pytest.mark.parametrize("fen,moves,end", [
    ("7k/5Q2/6K1/8/8/8/8/8 w - - 0 1", ["f7g7"], (1.0, "checkmate")),
    ("7k/8/6K1/5Q2/8/8/8/8 w - - 0 1", ["f5f7"], (0.5, "stalemate")),
    ("7k/8/8/8/8/8/8/K6R w - - 99 80", ["a1a2"], (0.5, "50 moves")),
    ("7k/8/8/8/8/8/8/K5NN w - - 0 1", [], None),
    ("7k/8/8/8/8/8/8/K6N w - - 0 1", [], (0.5, "material")),
    ("4k3/8/8/8/8/8/8/4K2R w K - 0 1", ["e1g1", "e8e7"], None),
    ("7k/8/8/8/8/8/8/K1R5 w - - 0 1", ["a1a2", "h8g8", "a2a1", "g8h8"] * 2, (0.5, "repetition"))])
def test_result(fen, moves, end):
    board = chess.Board(fen)
    for move in moves:
        board.push_uci(move)
    assert chess2_match.result(board) == end


def match(tmp_path, body, monkey=""):
    """Both games of one pair against the random player, on a short clock."""
    tree = tmp_path / "bot"
    tree.mkdir()
    (tree / "bot.py").write_text(f"import time\nclass B:\n    def choose(s, board, clock):\n        {body}\ndef make(name, seed=0): return B()\n")
    side, rival = tmp_path / "side.json", tmp_path / "random.json"
    side.write_text(json.dumps({"tree": "bot", "policy": "x", "factory": "bot:make"}))
    rival.write_text(json.dumps({"tree": str(ROOT / "rleval"), "policy": "x", "factory": "chess2_random_bot:make_bot"}))
    code = ("import sys, json\nfrom rleval import chess2_match as m\nfrom rleval.duel import load_side\n"
            f"m.BANK, m.STEP = 2.0, 0.05\nm._init(load_side(sys.argv[1]), load_side(sys.argv[2]))\nprint(json.dumps(m.play_pair(5)))")
    done = subprocess.run([sys.executable, "-c", code, str(rival), str(side)], cwd=ROOT, check=True, capture_output=True, text=True)
    return json.loads(done.stdout)


@pytest.mark.parametrize("body,reason", [("return 'e9e9'", "illegal move"), ("return None", "illegal move"), ("raise ValueError", "crash"),
                                         ("import os; os._exit(1)", "crash"), ("time.sleep(5)", "time")])
def test_a_bad_answer_loses_the_game(tmp_path, body, reason):
    row = match(tmp_path, body)
    assert row["games"] == [0, 0] and row["ends"] == [reason] * 2 and row["faults"] == {"candidate": 2, "baseline": 0}


def test_the_clock_runs_down_and_gains_after_each_move(tmp_path):
    row = match(tmp_path, "assert clock.increment == 0.05 and clock.theirs > 0 and clock.mine <= 2.05 + 0.05 * len(board.move_stack); "
                          "time.sleep(0.2); return next(iter(board.legal_moves))")
    assert row["ends"] == ["time"] * 2 and row["games"] == [0, 0]
    assert 11 <= row["decisions"]["candidate"] / 2 <= 14


def test_a_bot_cannot_change_the_game(tmp_path):
    row = match(tmp_path, "m = next(iter(board.legal_moves)); board.clear(); return m")
    assert row["faults"]["candidate"] == 0
