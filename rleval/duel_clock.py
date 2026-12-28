"""Sheng Ji duels where the candidate plays on a clock, so that thinking longer is not a way to win.

    python -m rleval.duel_clock --referee server --baseline start.json --candidate side.json \\
        --seed0 N --deals 200 --workers 8 --out runs/duel.jsonl

The options, games and score are rleval.duel's, and so is its limit for one decision. The clock is rleval.move_clock's: one for
each round, shared by the candidate's two seats, for burying and playing cards. Declaring is not on it.
"""
from rleval import duel
from rleval.duel import _init as duel_init
from rleval.move_clock import MoveClock


class ClockSide(MoveClock, duel.Side):
    BANK, STEP, TIMED = 5.0, 0.35, ("bury", "play")


def _init(referee: str, baseline: dict, candidate: dict, fallback: str = duel.FALLBACK, target: float = duel.TARGET,
          limit: float | None = None, pace: float | None = None) -> None:
    duel_init(referee, baseline, candidate, fallback, target, limit, pace)
    duel._SIDES["candidate"] = ClockSide(candidate, target, limit, pace, fresh=True)


def main() -> None:
    from rleval import duel_clock  # not __main__, so that worker processes can find _init by name
    duel._init = duel_clock._init
    duel.main()


if __name__ == "__main__":
    main()
