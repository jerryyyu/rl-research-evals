"""How much faster is a sped-up chess bot, and does it still play the same moves?

    python -m rleval.chess2_speed --baseline BASE/side.json --candidate side.json \\
        --seed0 N --games 10 --workers 4 --out speed.jsonl
    python -m rleval.chess2_speed --summarize speed.jsonl

The original plays whole games against itself, by the rules of chess2_match, one process playing both colours. Both versions are then
asked for every one of those moves, one game at a time, taking turns on one processor core. After each answer the game
continues with the original's move, so one difference does not lead to others.

Moves: every answer must be the original's. The bot searches a fixed number of positions and has no clock, so it repeats itself.

Time: from the first request of a game to the last answer. All processor time used anywhere on the machine in between
counts, as in rleval.speed, which also turns the rows into a score.
"""

from __future__ import annotations

import chess

from .chess2_match import BANK, STEP, ClockSide, opening, result
from .duel import Row, SideSpec, bot_seed
from .speed import ANSWER_LIMIT, Game, Job, Step

CLOCK = (BANK, BANK, STEP)  # always full: the bots do not use it


def unhurried(spec: SideSpec) -> ClockSide:
    side = ClockSide(spec)
    side.limits["choose"] = ANSWER_LIMIT
    return side


def script(job: Job) -> list[Step]:
    seed, _, baseline, _ = job
    board, moves, steps = chess.Board(), opening(seed), list[Step]()
    for move in moves:
        board.push_uci(move)
    side = GAME.start(baseline, seed)
    try:
        while result(board) is None:
            move, step = GAME.step([side], "choose", moves=moves, clock=CLOCK)
            if chess.Move.from_uci(move) not in board.legal_moves:
                raise RuntimeError(f"the original failed: {move} {side.errors}")
            steps.append(step)
            board.push_uci(move)
            moves = [*moves, move]
    finally:
        side.stop()
    return steps


GAME = Game(unhurried, lambda seed: bot_seed(seed, 0), "move", script)
replay = GAME.replay


def measure(
    seeds: list[int], baseline: SideSpec, candidate: SideSpec, workers: int, *, shared: bool = False
) -> list[Row]:
    return GAME.measure(seeds, None, baseline, candidate, [], workers, shared)


if __name__ == "__main__":
    GAME.main(__doc__)
