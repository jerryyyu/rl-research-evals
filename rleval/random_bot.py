"""Uniform-ish random legal play. The floor of the from-scratch task, and its referee's fallback.

It needs only ``shengji.engine``. Every play is legal by construction: a follower keeps the led
suit, then the tractor or pairs the lead obliges, then fills with random cards.
"""

import importlib
import random
from typing import Any, TypeAlias

Round: TypeAlias = Any  # the engine's round
Cards: TypeAlias = list[str]


class RandomBot:
    def __init__(self, policy: str = "random", seed: int | None = None) -> None:  # noqa: ARG002  every factory gets it
        self.rng = random.Random(seed)

    def decide_declare(self, rnd: Round, seat: int, final: bool = False) -> Cards | None:  # noqa: ARG002, FBT001, FBT002
        options = rnd.declare_options(seat)
        return self.rng.choice(options) if options and self.rng.random() < 0.1 else None

    def decide_bury(self, rnd: Round, seat: int) -> Cards:
        return self.rng.sample(rnd.hands[seat], 8)

    def decide_play(self, rnd: Round, seat: int) -> Cards:
        hand = list(rnd.hands[seat])
        if not rnd.trick.plays:
            card = self.rng.choice(hand)
            return [card, card] if hand.count(card) == 2 and self.rng.random() < 0.5 else [card]
        return self._follow(hand, rnd.trick.plays[0].cards, rnd.ordering)

    def _follow(self, hand: Cards, lead: Cards, ordering: Any) -> Cards:  # noqa: ANN401
        combos = importlib.import_module("shengji.engine.combos")

        led = ordering.eff_suit(lead[0])
        suit = [c for c in hand if ordering.eff_suit(c) == led]
        if len(suit) <= len(lead):
            rest = [c for c in hand if ordering.eff_suit(c) != led]
            return suit + self.rng.sample(rest, len(lead) - len(suit))
        shape = combos.decompose(lead, ordering)
        if len(shape.components) == 1 and shape.components[0].kind == "tractor":
            pairs = shape.components[0].pair_len
            runs = combos.find_tractor_runs(suit, ordering, pairs)
            if runs:
                return list(self.rng.choice(runs))
        doubles = [c for c in sorted(set(suit)) if suit.count(c) == 2]
        need = min(shape.n_pairs, len(doubles))
        play = [c for c in self.rng.sample(doubles, need) for _ in range(2)]
        for c in play:
            suit.remove(c)
        return play + self.rng.sample(suit, len(lead) - len(play))


make_bot = RandomBot
