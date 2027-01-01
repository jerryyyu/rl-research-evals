"""A random legal player: the referee's stand-in for a side that faults, and the first opponent."""

from __future__ import annotations

import random
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from go9 import Game


def random_move(game: Game, rng: random.Random) -> int:
    """A random legal move that does not fill one of its own single-point eyes; pass if there is none."""
    from go9 import EMPTY, NEIGHBOURS, PASS, POINTS  # noqa: PLC0415  by now this name may mean go19

    points = [p for p in range(POINTS) if game.board[p] == EMPTY]
    rng.shuffle(points)
    for p in points:
        if any(game.board[n] != game.to_play for n in NEIGHBOURS[p]) and game.is_legal(p):
            return p
    return PASS


class RandomBot:
    def __init__(self, seed: int = 0) -> None:
        self.rng = random.Random(seed)

    def choose(self, game: Game) -> int:
        return random_move(game, self.rng)


def make_bot(name: str, seed: int = 0) -> RandomBot:  # noqa: ARG001  every factory gets the side file's policy
    return RandomBot(seed)
