"""One side's Sheng Ji bots, in their own process."""

from collections.abc import Iterable
from typing import Any, TypeAlias

from __init__ import Bot, MakeBot, serve

Round: TypeAlias = Any  # the engine's round, from the tree this process runs in
Cards: TypeAlias = dict[str, list[str] | None]


def cards(reply: Iterable[str] | None) -> Cards:
    return {"cards": list(reply) if reply else None}


class Player:
    def __init__(self, make: MakeBot) -> None:
        self.make = make
        self.bots: dict[int, Bot] = {}

    def new(self, seeds: dict[int, int]) -> Cards:
        self.bots = {s: self.make(seed) for s, seed in seeds.items()}
        return cards(None)

    def observe(self, seat: int, round: Round) -> Cards:
        if hook := getattr(self.bots[seat], "observe_public", None):
            hook(round)
        return cards(None)

    def declare(self, seat: int, round: Round, final: bool) -> Cards:  # noqa: FBT001  called by name only
        return cards(self.bots[seat].decide_declare(round, seat, final=final))

    def bury(self, seat: int, round: Round) -> Cards:
        return cards(self.bots[seat].decide_bury(round, seat))

    def play(self, seat: int, round: Round) -> Cards:
        return cards(self.bots[seat].decide_play(round, seat))


if __name__ == "__main__":
    serve(Player)
