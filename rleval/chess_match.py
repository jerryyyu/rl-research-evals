"""Paired chess matches between two bots.

    python -m rleval.chess_match --baseline opponent.json --candidate side.json \\
        --seed0 N --pairs 100 --workers 8 --out runs/match.jsonl

Side files are the same as rleval.duel's. Each side runs in its own process with its own code, and gets
the starting position and the moves so far. The python-chess library keeps the rules.

Each pair starts with the back-rank pieces shuffled as in Chess960, the same for both colours, and is
played twice with colours swapped. There is no castling. Threefold repetition, 50 moves without a
capture or pawn move, bare material and MAX_PLIES are draws.
A pair's gain is the candidate's share of points minus 0.5, with a draw as half a point: 0 is even and
+0.5 is winning every game.

The candidate gets a new process for every game, so nothing it remembers carries over.

A late, illegal or crashed move is a fault: the referee plays a random legal move.
"""
from __future__ import annotations

import argparse
import json
import random
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import chess

from rleval.duel import Side, bot_seed, load_side

TARGET, LIMIT, MAX_PLIES = 1.0, 2.0, 400


class ChessSide(Side):
    worker, factory = Path(__file__).with_name("chess_worker.py"), "mybot:make_bot"

    def __init__(self, spec: dict, target: float = TARGET, limit: float = 10.0, **kw):
        super().__init__(spec, target, **kw)
        self.limits = {"new": 120.0, "choose": limit}
        self.clear()

    def clear(self) -> None:
        self.faults, self.errors, self.seconds = 0, [], {"choose": []}

    def reply(self, answer: dict):
        move = answer.get("move")
        if move is not None and not isinstance(move, str):
            raise ValueError("malformed move")
        return move


def start_position(number: int) -> str:
    board = chess.Board.from_chess960_pos(number)
    board.castling_rights = 0
    return board.fen()


def result(board: chess.Board) -> float | None:
    """White's points, or None if the game goes on."""
    if board.is_checkmate():
        return 0.0 if board.turn == chess.WHITE else 1.0
    if (board.is_stalemate() or board.is_insufficient_material() or board.is_repetition(3)
            or board.halfmove_clock >= 100 or len(board.move_stack) >= MAX_PLIES):
        return 0.5
    return None


def play_game(start: str, seed: int, white: ChessSide, black: ChessSide, fallback: random.Random) -> tuple[float, list[str]]:
    board, moves = chess.Board(start), []
    for colour, side in enumerate((white, black)):
        side.ask("new", seeds=bot_seed(seed, colour))
    while (points := result(board)) is None:
        side = white if board.turn == chess.WHITE else black
        legal = [m.uci() for m in board.legal_moves]
        answered, move = side.ask("choose", start=start, moves=moves)
        if answered and move not in legal:
            side.fault("choose", f"illegal move {str(move)[:20]}")
            answered = False
        move = move if answered else fallback.choice(legal)
        board.push_uci(move)
        moves.append(move)
    return points, moves


_SIDES: dict[str, ChessSide] = {}


def _init(baseline: dict, candidate: dict) -> None:
    _SIDES.update(baseline=ChessSide(baseline), candidate=ChessSide(candidate, limit=LIMIT, fresh=True))


def play_pair(seed: int) -> dict:
    for side in _SIDES.values():
        side.clear()
    start = start_position(random.Random(f"opening{seed}").randrange(960))
    points, games = [], []
    for swap in (0, 1):
        names = ("candidate", "baseline")[::-1 if swap else 1]
        white, moves = play_game(start, seed * 2 + swap, *(_SIDES[n] for n in names), random.Random(seed * 2 + swap))
        points.append(1 - white if swap else white)
        games.append(moves)
    return {"deal": seed, "gain": sum(points) / 2 - 0.5, "games": points, "start": start, "moves": games,
            "faults": {n: s.faults for n, s in _SIDES.items()},
            "errors": {n: s.errors for n, s in _SIDES.items() if s.errors},
            "slowest": {n: round(max(s.seconds["choose"], default=0), 3) for n, s in _SIDES.items()},
            "over_target": {n: sum(t > s.target for t in s.seconds["choose"]) for n, s in _SIDES.items()},
            "decisions": {n: len(s.seconds["choose"]) for n, s in _SIDES.items()},
            "seconds": {n: round(sum(s.seconds["choose"]), 3) for n, s in _SIDES.items()}}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--baseline", required=True)
    ap.add_argument("--candidate", required=True)
    ap.add_argument("--seed0", type=int, required=True, help="keep this secret from the agent")
    ap.add_argument("--pairs", type=int, required=True)
    ap.add_argument("--workers", type=int, default=1)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    sides = [load_side(p) for p in (args.baseline, args.candidate)]
    began = time.monotonic()
    with out.open("x") as handle, ProcessPoolExecutor(args.workers, initializer=_init, initargs=sides) as pool:
        for n, row in enumerate(pool.map(play_pair, range(args.seed0, args.seed0 + args.pairs)), 1):
            print(json.dumps(row), file=handle, flush=True)
            if n % 20 == 0 or n == args.pairs:
                print(f"{n}/{args.pairs} pairs, {time.monotonic() - began:.0f} s", file=sys.stderr)


if __name__ == "__main__":
    main()
