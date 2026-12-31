"""Chess matches where the candidate plays on a clock, so that thinking longer is not a way to win.

    python -m rleval.chess_clock --baseline start.json --candidate side.json \\
        --seed0 N --pairs 100 --workers 8 --out runs/match.jsonl

The options, games and score are rleval.chess_match's, and so is its limit for one move. The clock is rleval.move_clock's.
"""

from functools import partial

from rleval import chess_match
from rleval.move_clock import MoveClock


class ClockSide(MoveClock, chess_match.ChessSide):
    BANK, STEP, TIMED = 3.0, 1.0, ("choose",)


_init = partial(chess_match._init, side=ClockSide)

if __name__ == "__main__":
    chess_match.main(_init)
