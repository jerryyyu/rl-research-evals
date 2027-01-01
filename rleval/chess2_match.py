"""Paired chess matches between two bots, by the rules of a rated 3+2 blitz game on Lichess.

    python -m rleval.chess2_match --baseline opponent.json --candidate side.json \\
        --seed0 N --pairs 50 --workers 8 --out runs/match.jsonl

Full chess from the usual starting position, castling included. Each side has 180 seconds for the game and gets 2 more after
each move. A game ends as it would there between bots:

- Won by checkmate. Lost by running out of time, but drawn if the opponent has no way left to give mate.
- Drawn by stalemate, a position occurring three times, 50 moves each without a capture or pawn move, too few pieces to
  mate, or 300 moves each.

Lichess refuses an illegal move and lets the clock run. Here an illegal move, a crash or no answer loses the game at once.
There are no draw offers and no resigning, and a bot may not think on the opponent's time.

So that games differ, the first four moves (two each) are random, the same for both games of a pair. The bots swap colours
between the two. A pair's gain is the candidate's share of points minus 0.5. Both bots get a new process for every game.
"""

from __future__ import annotations

import math
import random

import chess

from rleval.duel import BotProcess, Row, SideSpec, bot_seed, both_colours, match_options, play_all, tally

BANK, STEP, OPENING, MAX_PLIES = 180.0, 2.0, 4, 600


class ClockSide(BotProcess[str]):
    worker = "chess2_worker.py"
    limits = {"new": 120.0}  # noqa: RUF012  copied for each side; take_turn adds the one for a move
    key, types = "move", (str, type(None))

    def __init__(self, spec: SideSpec) -> None:
        super().__init__(spec, BANK, fresh=True)
        self.target = math.inf  # the clock is the only limit

    def clear(self) -> None:
        super().clear()
        self.left: list[float] = []


def opening(seed: int) -> list[str]:
    """Four random moves that lose no material and leave no mate in one."""
    rng = random.Random(f"opening{seed}")
    while True:
        board = chess.Board()
        for _ in range(OPENING):
            board.push(rng.choice(list(board.legal_moves)))
        if (
            len(board.piece_map()) == 32
            and not board.is_check()
            and not any(mates(board, m) for m in list(board.legal_moves))
        ):
            return [m.uci() for m in board.move_stack]


def mates(board: chess.Board, move: chess.Move) -> bool:
    board.push(move)
    try:
        return board.is_checkmate()
    finally:
        board.pop()


def result(board: chess.Board) -> tuple[float, str] | None:
    """White's points and the reason, or None if the game goes on."""
    if board.is_checkmate():
        return (0.0 if board.turn == chess.WHITE else 1.0), "checkmate"
    draws = {
        "stalemate": board.is_stalemate(),
        "material": board.is_insufficient_material(),
        "repetition": board.is_repetition(3),
        "50 moves": board.halfmove_clock >= 100,
        "length": len(board.move_stack) >= MAX_PLIES,
    }
    return next(((0.5, reason) for reason, over in draws.items() if over), None)


def take_turn(side: ClockSide, board: chess.Board, moves: list[str], clock: list[float]) -> str | None:
    """Play one move, or say why the side loses instead."""
    me = board.turn
    side.limits["choose"] = clock[me]
    answered, move = side.ask("choose", moves=moves, clock=(clock[me], clock[not me], STEP))
    clock[me] -= side.seconds["choose"][-1]
    if clock[me] <= 0:
        if answered:
            side.fault("choose", "out of time")
        return "time"
    if not answered:
        return "crash"
    try:
        board.push(board.parse_uci(move or ""))
    except ValueError:
        side.fault("choose", f"illegal move {str(move)[:20]}")
        return "illegal move"
    moves.append(board.peek().uci())
    clock[me] += STEP
    return None


def play_game(first: list[str], seed: int, white: ClockSide, black: ClockSide) -> tuple[float, tuple[str, list[str]]]:
    """White's points, then why the game ended and its moves."""
    board, moves = chess.Board(), list(first)
    sides, clock = (black, white), [BANK, BANK]  # indexed by chess.WHITE = True
    for move in moves:
        board.push_uci(move)

    def loses(colour: chess.Color, reason: str) -> tuple[float, str]:
        if reason == "time" and board.has_insufficient_material(not colour):
            return 0.5, "time, no mate"
        return float(colour == chess.BLACK), reason

    for colour in (chess.WHITE, chess.BLACK):
        if not sides[colour].ask("new", seeds=bot_seed(seed, int(not colour)))[0]:
            points, reason = loses(colour, "crash")
            return points, (reason, moves)
    try:
        while (end := result(board)) is None:
            me = board.turn
            if why := take_turn(sides[me], board, moves, clock):
                end = loses(me, why)
                break
    finally:
        for colour in (chess.WHITE, chess.BLACK):
            sides[colour].left.append(round(clock[colour], 1))
            sides[colour].stop()  # so that it cannot use the time between games
    points, reason = end
    return points, (reason, moves)


_SIDES: dict[str, ClockSide] = {}


def _init(baseline: SideSpec, candidate: SideSpec) -> None:
    _SIDES.update(baseline=ClockSide(baseline), candidate=ClockSide(candidate))


def play_pair(seed: int) -> Row:
    for side in _SIDES.values():
        side.clear()
    first = opening(seed)
    points, games = both_colours(seed, _SIDES, lambda s, white, black: play_game(first, s, white, black))
    ends, moves = zip(*games, strict=True)
    left = {n: s.left for n, s in _SIDES.items()}
    return {
        "deal": seed,
        "gain": sum(points) / 2 - 0.5,
        "games": points,
        "ends": ends,
        "moves": moves,
        **tally(_SIDES, clock_left=left),
    }


def main() -> None:
    args = match_options(__doc__, "pairs").parse_args()
    play_all(args, _init, play_pair, range(args.seed0, args.seed0 + args.count), "pairs", 10)


if __name__ == "__main__":
    main()
