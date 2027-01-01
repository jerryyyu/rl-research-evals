"""Sheng Ji duels where the candidate plays on a clock, so that thinking longer is not a way to win.

    python -m rleval.duel_clock --referee server --baseline start.json --candidate side.json \\
        --seed0 N --deals 200 --workers 8 --out runs/duel.jsonl

The options, games and score are rleval.duel's, and so is its limit for one decision. The clock is rleval.move_clock's: one for
each round, shared by the candidate's two seats, for burying and playing cards. Declaring is not on it.
"""

from functools import partial

from rleval import duel
from rleval.move_clock import MoveClock


class ClockSide(MoveClock, duel.Side):
    BANK, STEP, TIMED = 5.0, 0.35, ("bury", "play")


_init = partial(duel._init, side=ClockSide)

if __name__ == "__main__":
    duel.main(_init)
