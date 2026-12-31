"""One side's Catan bots, in their own process.

History arrives as the events since the seat's last decision, so a long game stays cheap to send.
"""

import json
from typing import Any, TypeAlias

from __init__ import Bot, MakeBot, serve

View: TypeAlias = Any  # the engine's observation, from the tree this process runs in


class Player:
    def __init__(self, make: MakeBot) -> None:
        self.make = make
        self.bots: dict[int, Bot] = {}
        self.events: dict[int, list[object]] = {}

    def new(self, seeds: dict[int, int]) -> dict[str, object]:
        self.bots = {s: self.make(seed) for s, seed in seeds.items()}
        self.events = {s: [] for s in seeds}
        return {}

    def choose(self, seat: int, view: View, events: list[object]) -> dict[str, object]:
        self.events[seat] += events
        if getattr(self.bots[seat], "needs_history", True):
            object.__setattr__(view, "events", tuple(self.events[seat]))
        action = self.bots[seat].choose(view, seat)
        json.dumps(action)  # one that cannot be sent is a fault; it must not end the process
        return {"action": action}


if __name__ == "__main__":
    serve(Player)
