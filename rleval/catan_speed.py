"""How much faster is a sped-up Catan bot, and does it still make the same decisions?

    python -m rleval.catan_speed --referee BASE/server --baseline BASE/side.json --candidate side.json \\
        --steady BASE/noise/1.json --seed0 N --games 10 --workers 4 --out speed.jsonl
    python -m rleval.catan_speed --summarize speed.jsonl

The original plays whole games against itself, from all four seats. Both versions are then asked for every one of those
decisions, one game at a time, taking turns on one processor core. After each answer the game continues with the original's
decision, so one difference does not lead to others.

Decisions: the answer must equal the original's wherever it counts. ``--steady`` names side files of the same bot with a
little noise added to its network. Where one of them decides otherwise, the choice is too close to call and does not count.

Time: from the first request of a game to the last answer. All processor time used anywhere on the machine in between
counts, as in rleval.speed, which also turns the rows into a score.
"""

from __future__ import annotations

import importlib
import sys

from .catan_table import Action, CatanSide, Game, events_since, observe, play
from .duel import SEATS, BotProcess
from .speed import ANSWER_LIMIT, Job, Step, seat_seeds
from .speed import Game as Timed


def script(job: Job) -> list[Step]:
    seed, tree, baseline, steady = job
    sys.path[:0] = [str(tree)]
    game: Game = importlib.import_module("catan_ai.engine").Game.new([f"P{s}" for s in SEATS], seed)
    sides, steps, sent = list[BotProcess[Action]](), list[Step](), dict.fromkeys(SEATS, 0)

    def decide(seat: int) -> None:
        action: Action
        events, sent[seat] = events_since(game, seat, sent[seat]), len(game.events)
        action, step = GAME.step(sides, "choose", seat=seat, view=observe(game, seat), events=events)
        steps.append(step)
        game.apply(seat, action)

    try:
        for spec in (baseline, *steady):
            sides.append(GAME.start(spec, seed))
        play(game, decide)
    finally:
        for side in sides:
            side.stop()
    return steps


GAME = Timed(lambda spec: CatanSide(spec, limit=ANSWER_LIMIT), seat_seeds, "action", script)
replay, measure = GAME.replay, GAME.measure

if __name__ == "__main__":
    GAME.main(__doc__, tree=True)
