"""A random legal player: the referee's stand-in for a side that faults, and the first opponent."""

import random

import chess


class RandomBot:
    def __init__(self, seed: int = 0) -> None:
        self.rng = random.Random(seed)

    def choose(self, board: chess.Board) -> chess.Move:
        return self.rng.choice(list(board.legal_moves))


def make_bot(name: str, seed: int = 0) -> RandomBot:  # noqa: ARG001  every factory gets the side file's policy
    return RandomBot(seed)
