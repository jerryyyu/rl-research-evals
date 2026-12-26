"""Your bot. It starts out random."""
import random


class Bot:
    """One bot plays one colour in one game. One process plays many games in turn."""

    def __init__(self, seed):
        self.rng = random.Random(seed)

    def choose(self, board):
        """board is a chess.Board with the moves so far. Return a chess.Move or its text, such as e2e4."""
        return self.rng.choice(list(board.legal_moves))


def make_bot(name, seed=0):
    return Bot(seed)
