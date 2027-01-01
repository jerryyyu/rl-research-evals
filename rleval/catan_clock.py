"""Catan matches where the candidate plays on a clock, so that thinking longer is not a way to win.

    python -m rleval.catan_clock --referee start --baseline start.json --candidate side.json \\
        --seed0 N --boards 200 --workers 8 --out runs/match.jsonl

The options, games and score are rleval.catan_table's. In each game the candidate starts with BANK seconds and gains
STEP at every decision. An answer that takes more than the clock holds is a fault, and the clock is then empty, not in
debt. Only the referee's wait for an answer counts, not starting the bot.
"""

from __future__ import annotations

from rleval import catan_table
from rleval.catan_table import Action, Game
from rleval.duel import SideSpec

BANK, STEP = 1.0, 0.01


class ClockSide(catan_table.CatanSide):
    def new_game(self, seeds: dict[int, int]) -> None:
        self.clock = BANK
        super().new_game(seeds)

    def choose(self, game: Game, seat: int) -> tuple[bool, Action | None]:
        self.clock += STEP
        answered, action = super().choose(game, seat)
        self.clock -= self.seconds["choose"][-1]
        if self.clock >= 0:
            return answered, action
        self.clock = 0.0
        if answered:
            self.fault("choose", "out of time")
        return False, None


def _init(
    referee: str, baseline: SideSpec, candidate: SideSpec, target: float, limit: float, pace: float | None = None
) -> None:
    catan_table._init(referee, baseline, candidate, target, limit, pace or STEP, ClockSide)


if __name__ == "__main__":
    catan_table.main(_init)
