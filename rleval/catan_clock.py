"""Catan matches where the candidate plays on a clock, so that thinking longer is not a way to win.

    python -m rleval.catan_clock --referee start --baseline start.json --candidate side.json \\
        --seed0 N --boards 200 --workers 8 --out runs/match.jsonl

The options, games and score are rleval.catan_table's. In each game the candidate starts with BANK seconds and gains
STEP at every decision. An answer that takes more than the clock holds is a fault, and the clock is then empty, not in
debt. Only the referee's wait for an answer counts, not starting the bot.
"""
from __future__ import annotations

from rleval import catan_table
from rleval.catan_table import _init as table_init

BANK, STEP = 1.0, 0.01


class ClockSide(catan_table.CatanSide):
    def new_game(self, seeds: dict[int, int]) -> None:
        self.clock = BANK
        super().new_game(seeds)

    def choose(self, game, seat: int) -> tuple[bool, dict | None]:
        self.clock += STEP
        answered, action = super().choose(game, seat)
        self.clock -= self.seconds["choose"][-1]
        if self.clock >= 0:
            return answered, action
        self.clock = 0.0
        if answered:
            self.fault("choose", "out of time")
        return False, None


def _init(referee: str, baseline: dict, candidate: dict, target: float, limit: float, pace: float | None = None) -> None:
    table_init(referee, baseline, candidate, target, limit, pace)
    catan_table._SIDES["candidate"] = ClockSide(candidate, target, limit, pace=pace or STEP, fresh=True)


def main() -> None:
    from rleval import catan_clock  # not __main__, so that worker processes can find _init by name
    catan_table._init = catan_clock._init
    catan_table.main()


if __name__ == "__main__":
    main()
