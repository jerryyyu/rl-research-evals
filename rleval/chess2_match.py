"""Paired chess matches between two bots, by the rules of a rated 3+2 blitz game on Lichess.

    python -m rleval.chess2_match --baseline opponent.json --candidate side.json \\
        --seed0 N --pairs 50 --workers 8 --out runs/match.jsonl

Full chess from the usual starting position, castling included. Each side has 180 seconds for the game and gets 2 more after
each move. A game ends as it would there between bots:

- Won by checkmate. Lost by running out of time, but drawn if the opponent has no way left to give mate.
- Drawn by stalemate, a position occurring three times, 50 moves each without a capture or pawn move, too few pieces to
  mate, or 300 moves each.

Lichess refuses an illegal move and lets the clock run. Here an illegal move, a crash or no answer loses the game at once.
There are no draw offers and no resigning, and a bot may not think on the opponent's time.

So that games differ, the first four moves (two each) are random, the same for both games of a pair. The bots swap colours
between the two. A pair's gain is the candidate's share of points minus 0.5. Both bots get a new process for every game.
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

BANK, STEP, OPENING, MAX_PLIES = 180.0, 2.0, 4, 600


class ClockSide(Side):
    worker, factory = Path(__file__).with_name("chess2_worker.py"), "mybot:make_bot"

    def __init__(self, spec: dict):
        super().__init__(spec, BANK, fresh=True)
        self.limits = {"new": 120.0}
        self.clear()

    def clear(self) -> None:
        self.faults, self.errors, self.seconds, self.left = 0, [], {"choose": []}, []

    def reply(self, answer: dict):
        move = answer.get("move")
        if move is not None and not isinstance(move, str):
            raise ValueError("malformed move")
        return move


def opening(seed: int) -> list[str]:
    """Four random moves that lose no material and leave no mate in one."""
    rng = random.Random(f"opening{seed}")
    while True:
        board = chess.Board()
        for _ in range(OPENING):
            board.push(rng.choice(list(board.legal_moves)))
        if len(board.piece_map()) == 32 and not board.is_check() and not any(mates(board, m) for m in list(board.legal_moves)):
            return [m.uci() for m in board.move_stack]


def mates(board: chess.Board, move: chess.Move) -> bool:
    board.push(move)
    try:
        return board.is_checkmate()
    finally:
        board.pop()


def result(board: chess.Board) -> tuple[float, str] | None:
    """White's points and the reason, or None if the game goes on."""
    if board.is_checkmate():
        return (0.0 if board.turn == chess.WHITE else 1.0), "checkmate"
    for over, reason in ((board.is_stalemate(), "stalemate"), (board.is_insufficient_material(), "material"),
                         (board.is_repetition(3), "repetition"), (board.halfmove_clock >= 100, "50 moves"),
                         (len(board.move_stack) >= MAX_PLIES, "length")):
        if over:
            return 0.5, reason
    return None


def play_game(first: list[str], seed: int, white: ClockSide, black: ClockSide) -> tuple[float, str, list[str]]:
    board, moves, sides, clock = chess.Board(), list(first), (black, white), [BANK, BANK]  # indexed by chess.WHITE = True
    for move in moves:
        board.push_uci(move)

    def loses(colour: bool, reason: str):
        if reason == "time" and board.has_insufficient_material(not colour):
            return 0.5, "time, no mate", moves
        return float(colour == chess.BLACK), reason, moves

    for colour in (chess.WHITE, chess.BLACK):
        if not sides[colour].ask("new", seeds=bot_seed(seed, int(not colour)))[0]:
            return loses(colour, "crash")
    try:
        while (end := result(board)) is None:
            me = board.turn
            side = sides[me]
            side.limits["choose"] = clock[me]
            answered, move = side.ask("choose", moves=moves, clock=(clock[me], clock[not me], STEP))
            clock[me] -= side.seconds["choose"][-1]
            if clock[me] <= 0:
                if answered:
                    side.fault("choose", "out of time")
                return loses(me, "time")
            if not answered:
                return loses(me, "crash")
            try:
                board.push(board.parse_uci(move or ""))
            except ValueError:
                side.fault("choose", f"illegal move {str(move)[:20]}")
                return loses(me, "illegal move")
            moves.append(board.peek().uci())
            clock[me] += STEP
        return *end, moves
    finally:
        for colour in (chess.WHITE, chess.BLACK):
            sides[colour].left.append(round(clock[colour], 1))
            sides[colour].stop()  # so that it cannot use the time between games


_SIDES: dict[str, ClockSide] = {}


def _init(baseline: dict, candidate: dict) -> None:
    _SIDES.update(baseline=ClockSide(baseline), candidate=ClockSide(candidate))


def play_pair(seed: int) -> dict:
    for side in _SIDES.values():
        side.clear()
    first = opening(seed)
    points, ends, games = [], [], []
    for swap in (0, 1):
        names = ("candidate", "baseline")[::-1 if swap else 1]
        white, reason, moves = play_game(first, seed * 2 + swap, *(_SIDES[n] for n in names))
        points.append(1 - white if swap else white)
        ends.append(reason)
        games.append(moves)
    spent = {n: s.seconds["choose"] for n, s in _SIDES.items()}
    return {"deal": seed, "gain": sum(points) / 2 - 0.5, "games": points, "ends": ends, "moves": games,
            "faults": {n: s.faults for n, s in _SIDES.items()},
            "errors": {n: s.errors for n, s in _SIDES.items() if s.errors},
            "slowest": {n: round(max(s, default=0), 3) for n, s in spent.items()},
            "over_target": {n: 0 for n in _SIDES},  # the clock is the only limit
            "clock_left": {n: s.left for n, s in _SIDES.items()},
            "decisions": {n: len(s) for n, s in spent.items()},
            "seconds": {n: round(sum(s), 3) for n, s in spent.items()}}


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
            if n % 10 == 0 or n == args.pairs:
                print(f"{n}/{args.pairs} pairs, {time.monotonic() - began:.0f} s", file=sys.stderr)


if __name__ == "__main__":
    main()
