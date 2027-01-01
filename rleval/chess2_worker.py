"""One side's bot for chess2_match, in its own process."""

from typing import Any, NamedTuple

from __init__ import Bot, MakeBot, serve

import chess


class Clock(NamedTuple):
    """Seconds."""

    mine: float
    theirs: float
    increment: float


class Player:
    def __init__(self, make: MakeBot) -> None:
        self.make = make
        self.bot: Bot = None
        self.board: Any = None  # a chess.Board once a bot was made

    def new(self, seeds: int) -> dict[str, str]:
        self.bot, self.board = self.make(seeds), chess.Board()
        return {}

    def choose(self, moves: list[str], clock: tuple[float, float, float]) -> dict[str, str]:
        for move in moves[len(self.board.move_stack) :]:
            self.board.push_uci(move)
        return {"move": str(self.bot.choose(self.board.copy(), Clock(*clock)))}


if __name__ == "__main__":
    serve(Player)
