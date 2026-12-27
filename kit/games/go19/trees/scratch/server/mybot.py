"""Your bot. It starts out random."""
import random

from go19 import PASS, POINTS


class Bot:
    """One bot plays one colour in one game. One process plays many games in turn."""

    def __init__(self, seed):
        self.rng = random.Random(seed)

    def choose(self, game):
        """game is a go19.Game with the moves so far. Return a point from 0 to 360, or PASS."""
        moves = [m for m in game.legal() if m != PASS]
        return self.rng.choice(moves) if moves else PASS


def make_bot(name, seed=0):
    return Bot(seed)
