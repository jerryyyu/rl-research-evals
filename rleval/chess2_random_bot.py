"""A random legal player: the referee's stand-in for a side that faults, and the first opponent."""
import random


class RandomBot:
    def __init__(self, seed=0):
        self.rng = random.Random(seed)

    def choose(self, board, clock):
        return self.rng.choice(list(board.legal_moves))


def make_bot(name, seed=0):
    return RandomBot(seed)
