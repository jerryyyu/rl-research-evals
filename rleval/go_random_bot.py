"""A random legal player: the referee's stand-in for a side that faults, and the first opponent."""
import random


def random_move(game, rng):
    """A random legal move that does not fill one of its own single-point eyes; pass if there is none."""
    from go9 import EMPTY, NEIGHBOURS, PASS, POINTS
    points = [p for p in range(POINTS) if game.board[p] == EMPTY]
    rng.shuffle(points)
    for p in points:
        if any(game.board[n] != game.to_play for n in NEIGHBOURS[p]) and game.is_legal(p):
            return p
    return PASS


class RandomBot:
    def __init__(self, seed=0):
        self.rng = random.Random(seed)

    def choose(self, game):
        return random_move(game, self.rng)


def make_bot(name, seed=0):
    return RandomBot(seed)
