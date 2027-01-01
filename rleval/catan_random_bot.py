"""Random legal Catan play. The floor of the from-scratch task, and its referee's fallback."""

import random
from typing import Any


class RandomBot:
    def __init__(self, policy: str = "random", seed: int | None = None) -> None:  # noqa: ARG002  every factory gets it
        self.rng = random.Random(seed)

    def choose(self, view: Any, seat: int) -> dict[str, Any]:  # noqa: ANN401  the engine's observation
        return self.rng.choice(view.legal_actions(seat))


make_bot = RandomBot
