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

import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from go9 import BLACK, POINTS, SIZE, Game
from go_random_bot import random_move

from rleval.duel import BotProcess, Row, SideSpec, bot_seed, both_colours, match_options, play_all, tally

LIMIT = 2.0
INNER = [p for p in range(POINTS) if 0 < p % SIZE < SIZE - 1 and 0 < p // SIZE < SIZE - 1]


class GoSide(BotProcess[int]):
    worker = "go_worker.py"
    limits, target = {"new": 120.0, "choose": 10.0}, 1.0
    key, types = "move", (int, type(None))


def play_game(opening: list[int], seed: int, black: GoSide, white: GoSide, fallback: random.Random) -> Game:
    game = Game()
    for move in opening:
        game.play(move)
    for colour, side in enumerate((black, white), BLACK):
        side.ask("new", seeds=bot_seed(seed, colour))
    while not game.over:
        side = black if game.to_play == BLACK else white
        answered, move = side.ask("choose", moves=game.moves)
        if move is None or not game.is_legal(move):
            if answered:
                side.fault("choose", f"illegal move {move}")
            move = random_move(game, fallback)
        game.play(move)
    return game


_SIDES: dict[str, GoSide] = {}


def _init(baseline: SideSpec, candidate: SideSpec) -> None:
    _SIDES.update(baseline=GoSide(baseline), candidate=GoSide(candidate, limit=LIMIT, fresh=True))


def play_pair(seed: int) -> Row:
    for side in _SIDES.values():
        side.clear()
    opening = random.Random(f"opening{seed}").sample(INNER, 2)

    def play(seed: int, black: GoSide, white: GoSide) -> tuple[float, list[int]]:
        game = play_game(opening, seed, black, white, random.Random(seed))
        score = game.score()
        return 0.5 if score == 0 else float(score > 0), game.moves

    points, moves = both_colours(seed, _SIDES, play)
    return {"deal": seed, "gain": sum(points) / 2 - 0.5, "games": points, "moves": moves, **tally(_SIDES)}


def main() -> None:
    args = match_options(__doc__, "pairs").parse_args()
    play_all(args, _init, play_pair, range(args.seed0, args.seed0 + args.count), "pairs", 20)


if __name__ == "__main__":
    main()
