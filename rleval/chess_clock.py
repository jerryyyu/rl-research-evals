"""Chess matches where the candidate plays on a clock, so that thinking longer is not a way to win.

    python -m rleval.chess_clock --baseline start.json --candidate side.json \\
        --seed0 N --pairs 100 --workers 8 --out runs/match.jsonl

The options, games and score are rleval.chess_match's, and so is its limit for one move. The clock is rleval.move_clock's.
"""
from rleval import chess_match
from rleval.chess_match import _init as match_init
from rleval.move_clock import MoveClock


class ClockSide(MoveClock, chess_match.ChessSide):
    BANK, STEP, TIMED = 3.0, 1.0, ("choose",)


def _init(baseline: dict, candidate: dict) -> None:
    match_init(baseline, candidate)
    chess_match._SIDES["candidate"] = ClockSide(candidate, limit=chess_match.LIMIT, fresh=True)


def main() -> None:
    from rleval import chess_clock  # not __main__, so that worker processes can find _init by name
    chess_match._init = chess_clock._init
    chess_match.main()


if __name__ == "__main__":
    main()
