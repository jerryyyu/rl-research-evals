"""Your bot. It starts out random."""
import random


class Bot:
    """One bot plays one colour in one game."""

    def __init__(self, seed):
        self.rng = random.Random(seed)

    def choose(self, board, clock):
        """board is a chess.Board with all moves so far. clock has the seconds left: mine, theirs and increment, the
        seconds I get back after this move. Return a chess.Move or its text, such as e2e4; castling is e1g1."""
        return self.rng.choice(list(board.legal_moves))


def make_bot(name, seed=0):
    return Bot(seed)
