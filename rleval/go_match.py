"""Paired 9x9 Go matches between two bots.

    python -m rleval.go_match --baseline opponent.json --candidate side.json \\
        --seed0 N --pairs 100 --workers 8 --out runs/match.jsonl

Side files are the same as rleval.duel's. Each side runs in its own process with its own code, and gets
the list of moves so far. go9.py beside this file keeps the rules.

Each pair starts from two random stones, one of each colour, and is played twice with colours swapped.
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

sys.path.insert(0, str(Path(__file__).resolve().parent))
from go9 import BLACK, PASS, POINTS, SIZE, Game  # noqa: E402
from go_random_bot import random_move  # noqa: E402
from rleval.duel import Side, bot_seed, load_side  # noqa: E402

TARGET, LIMIT = 1.0, 2.0
INNER = [p for p in range(POINTS) if 0 < p % SIZE < SIZE - 1 and 0 < p // SIZE < SIZE - 1]


class GoSide(Side):
    worker, factory = Path(__file__).with_name("go_worker.py"), "mybot:make_bot"

    def __init__(self, spec: dict, target: float = TARGET, limit: float = 10.0, **kw):
        super().__init__(spec, target, **kw)
        self.limits = {"new": 120.0, "choose": limit}
        self.clear()

    def clear(self) -> None:
        self.faults, self.errors, self.seconds = 0, [], {"choose": []}

    def reply(self, answer: dict):
        move = answer.get("move")
        if move is not None and type(move) is not int:
            raise ValueError("malformed move")
        return move


def play_game(opening: list[int], seed: int, black: GoSide, white: GoSide, fallback: random.Random) -> Game:
    game = Game()
    for move in opening:
        game.play(move)
    for colour, side in enumerate((black, white), BLACK):
        side.ask("new", seeds=bot_seed(seed, colour))
    while not game.over:
        side = black if game.to_play == BLACK else white
        answered, move = side.ask("choose", moves=game.moves)
        if answered and not game.is_legal(move if move is not None else -1):
            side.fault("choose", f"illegal move {move}")
            answered = False
        game.play(move if answered else random_move(game, fallback))
    return game


_SIDES: dict[str, GoSide] = {}


def _init(baseline: dict, candidate: dict) -> None:
    _SIDES.update(baseline=GoSide(baseline), candidate=GoSide(candidate, limit=LIMIT, fresh=True))


def play_pair(seed: int) -> dict:
    for side in _SIDES.values():
        side.clear()
    opening = random.Random(f"opening{seed}").sample(INNER, 2)
    points, moves = [], []
    for swap in (0, 1):
        names = ("candidate", "baseline")[::-1 if swap else 1]
        game = play_game(opening, seed * 2 + swap, *(_SIDES[n] for n in names), random.Random(seed * 2 + swap))
        black = 0.5 if game.score() == 0 else float(game.score() > 0)
        points.append(1 - black if swap else black)
        moves.append(game.moves)
    return {"deal": seed, "gain": sum(points) / 2 - 0.5, "games": points, "moves": moves,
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
