"""One side's Go bot, in its own process."""

from typing import Any

from __init__ import Bot, MakeBot, serve
from go9 import Game  # the referee's rules, from this file's folder


class Player:
    def __init__(self, make: MakeBot) -> None:
        self.make = make
        self.bot: Bot = None
        self.game: Any = None  # a Game once a bot was made

    def new(self, seeds: int) -> dict[str, int]:
        self.bot, self.game = self.make(seeds), Game()
        return {}

    def choose(self, moves: list[int]) -> dict[str, int]:
        for move in moves[len(self.game.moves) :]:
            self.game.play(move)
        return {"move": int(self.bot.choose(self.game.copy()))}


if __name__ == "__main__":
    serve(Player)
