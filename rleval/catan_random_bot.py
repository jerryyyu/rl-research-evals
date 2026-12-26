"""Random legal Catan play. The floor of the from-scratch task, and its referee's fallback."""
import random


class RandomBot:
    def __init__(self, policy: str = "random", seed: int | None = None):
        self.rng = random.Random(seed)

    def choose(self, view, seat):
        return self.rng.choice(view.legal_actions(seat))


def make_bot(policy="random", seed=None):
    return RandomBot(policy, seed)
