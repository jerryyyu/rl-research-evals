"""How much faster is a sped-up 19x19 Go bot, and does it still play the same moves?

    python -m rleval.go19_speed --baseline BASE/side.json --candidate side.json \\
        --seed0 N --games 4 --workers 4 --out speed.jsonl
    python -m rleval.go19_speed --summarize speed.jsonl

The original plays whole games against itself, by the rules of go19_match, one process playing both colours. Both versions are then
asked for every one of those moves, one game at a time, taking turns on one processor core. After each answer the game
continues with the original's move, so one difference does not lead to others.

Moves: every answer must be the original's. The bot plays a fixed number of playouts and has no clock, so it repeats itself.

Time: from the first request of a game to the last answer. All processor time used anywhere on the machine in between
counts, as in rleval.speed, which also turns the rows into a score.
"""

from __future__ import annotations

import random

import rleval.go19_match  # noqa: F401  # pyright: ignore[reportUnusedImport]  its import sets go_match to 19x19
from .duel import bot_seed
from .go_match import INNER, Game, GoSide
from .speed import ANSWER_LIMIT, Job, Step
from .speed import Game as Timed


def script(job: Job) -> list[Step]:
    seed, _, baseline, _ = job
    game, steps = Game(), list[Step]()
    for move in random.Random(f"opening{seed}").sample(INNER, 2):
        game.play(move)
    side = GAME.start(baseline, seed)
    try:
        while not game.over:
            move, step = GAME.step([side], "choose", moves=game.moves)
            if move is None or not game.is_legal(move):
                raise RuntimeError(f"the original failed: {move} {side.errors}")
            steps.append(step)
            game.play(move)
    finally:
        side.stop()
    return steps


GAME = Timed(lambda spec: GoSide(spec, limit=ANSWER_LIMIT), lambda seed: bot_seed(seed, 0), "move", script)
replay = GAME.replay

if __name__ == "__main__":
    GAME.main(__doc__, default=4)
