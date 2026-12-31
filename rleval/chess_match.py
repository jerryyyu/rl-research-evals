"""Paired chess matches between two bots.

    python -m rleval.chess_match --baseline opponent.json --candidate side.json \\
        --seed0 N --pairs 100 --workers 8 --out runs/match.jsonl

Side files are the same as rleval.duel's. Each side runs in its own process with its own code, and gets
the starting position and the moves so far. The python-chess library keeps the rules.

Each pair starts with the back-rank pieces shuffled as in Chess960, the same for both colours, and is
played twice with colours swapped. There is no castling. Threefold repetition, 50 moves without a
capture or pawn move, bare material and MAX_PLIES are draws.
A pair's gain is the candidate's share of points minus 0.5, with a draw as half a point: 0 is even and
+0.5 is winning every game.

The candidate gets a new process for every game, so nothing it remembers carries over.

A late, illegal or crashed move is a fault: the referee plays a random legal move.
"""

from __future__ import annotations

import random
from collections.abc import Callable

import chess

from rleval.duel import BotProcess, Row, SideSpec, bot_seed, both_colours, match_options, play_all, tally

LIMIT, MAX_PLIES = 2.0, 400


class ChessSide(BotProcess[str]):
    worker = "chess_worker.py"
    limits, target = {"new": 120.0, "choose": 10.0}, 1.0
    key, types = "move", (str, type(None))


def start_position(number: int) -> str:
    board = chess.Board.from_chess960_pos(number)
    board.castling_rights = 0
    return board.fen()


def result(board: chess.Board) -> float | None:
    """White's points, or None if the game goes on."""
    if board.is_checkmate():
        return 0.0 if board.turn == chess.WHITE else 1.0
    drawn = (
        board.is_stalemate()
        or board.is_insufficient_material()
        or board.is_repetition(3)
        or board.halfmove_clock >= 100
        or len(board.move_stack) >= MAX_PLIES
    )
    return 0.5 if drawn else None


def play_game(
    start: str, seed: int, white: ChessSide, black: ChessSide, fallback: random.Random
) -> tuple[float, list[str]]:
    board, moves = chess.Board(start), list[str]()
    for colour, side in enumerate((white, black)):
        side.ask("new", seeds=bot_seed(seed, colour))
    while (points := result(board)) is None:
        side = white if board.turn == chess.WHITE else black
        legal = [m.uci() for m in board.legal_moves]
        answered, move = side.ask("choose", start=start, moves=moves)
        if move not in legal:
            if answered:
                side.fault("choose", f"illegal move {str(move)[:20]}")
            move = fallback.choice(legal)
        board.push_uci(move)
        moves.append(move)
    return points, moves


_SIDES: dict[str, ChessSide] = {}


def _init(baseline: SideSpec, candidate: SideSpec, side: type[ChessSide] = ChessSide) -> None:
    _SIDES.update(baseline=ChessSide(baseline), candidate=side(candidate, limit=LIMIT, fresh=True))


def play_pair(seed: int) -> Row:
    for side in _SIDES.values():
        side.clear()
    start = start_position(random.Random(f"opening{seed}").randrange(960))
    points, games = both_colours(
        seed, _SIDES, lambda s, white, black: play_game(start, s, white, black, random.Random(s))
    )
    return {
        "deal": seed,
        "gain": sum(points) / 2 - 0.5,
        "games": points,
        "start": start,
        "moves": games,
        **tally(_SIDES),
    }


def main(init: Callable[..., None] | None = None) -> None:
    args = match_options(__doc__, "pairs").parse_args()
    play_all(args, init or _init, play_pair, range(args.seed0, args.seed0 + args.count), "pairs", 20)


if __name__ == "__main__":
    main()
