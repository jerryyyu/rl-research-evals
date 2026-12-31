"""One side's chess bot, in its own process."""

from __init__ import Bot, MakeBot, serve

import chess


class Player:
    def __init__(self, make: MakeBot) -> None:
        self.make = make
        self.bot: Bot = None
        self.board: chess.Board | None = None

    def new(self, seeds: int) -> dict[str, str]:
        self.bot, self.board = self.make(seeds), None
        return {}

    def choose(self, start: str, moves: list[str]) -> dict[str, str]:
        if self.board is None:
            self.board = chess.Board(start)
        for move in moves[len(self.board.move_stack) :]:
            self.board.push_uci(move)
        return {"move": str(self.bot.choose(self.board.copy()))}


if __name__ == "__main__":
    serve(Player)
