"""Catan referee tests. They need a Catan tree: CATAN_SERVER=/path/to/a/folder/holding/catan_ai."""
import os
import random
import sys
from dataclasses import replace

import pytest

from rleval import catan_table
from rleval.catan_random_bot import RandomBot

TREE = os.environ.get("CATAN_SERVER")
pytestmark = pytest.mark.skipif(not TREE, reason="set CATAN_SERVER to a folder holding catan_ai")
RANDOM = {"tree": TREE, "policy": "random", "factory": "catan_random_bot:make_bot"}


@pytest.fixture(autouse=True)
def rules(monkeypatch):
    monkeypatch.syspath_prepend(TREE or "")


def match(tmp_path, body, seed=11, seat=1, **clock):
    (tmp_path / "hostile.py").write_text(
        "import os, time\nfrom catan_random_bot import RandomBot\nclass B(RandomBot):\n    n = 0\n"
        f"    def choose(self, view, seat):\n{body}\ndef make(p, seed=None): return B(p, seed)\n")
    spec = {"tree": str(tmp_path), "policy": "x", "factory": "hostile:make"}
    os.symlink(os.path.join(TREE, "catan_ai"), tmp_path / "catan_ai")
    sides = {"baseline": catan_table.CatanSide(RANDOM), "candidate": catan_table.CatanSide(spec, **clock)}
    try:
        return catan_table.play_game(seed, seat, sides), sides["candidate"], sides["baseline"]
    finally:
        for side in sides.values():
            side.stop()


@pytest.mark.parametrize("move", ["return {'type': 'win'}", "raise RuntimeError('x')", "return None", "return [1]",
                                  "return {'type': object()}", "print('{\"ok\": true}'); return 7", "os._exit(3)"])
def test_bad_moves_are_faults_and_the_game_finishes(tmp_path, move):
    winner, bad, good = match(tmp_path, f"        self.n += 1\n        if self.n % 9 == 0:\n            {move}\n"
                                        "        return super().choose(view, seat)")
    assert winner is not None and bad.faults > 0 and good.faults == 0


def test_a_stalled_bot_forfeits_the_decision(tmp_path):
    winner, bad, good = match(tmp_path, "        if view.turn == 5:\n            time.sleep(60)\n"
                                        "        return super().choose(view, seat)", target=0.1, limit=0.5)
    assert winner is not None and bad.faults >= 1 and max(bad.seconds["choose"]) < 2


def test_endless_offers_end_the_turn(tmp_path):
    body = ("        if view.phase == 'actions':\n            hand = view.players[seat].resources\n"
            "            held = [r.value for r, n in hand.items() if n]\n            if held:\n"
            "                want = 'ore' if held[0] != 'ore' else 'wool'\n"
            "                return {'type': 'offer_trade', 'recipient': (seat + 1) % 4,\n"
            "                        'give': {held[0]: 1}, 'receive': {want: 19}}\n        return super().choose(view, seat)")
    winner, bad, _ = match(tmp_path, body)
    assert winner is not None and any("too many" in e for e in bad.errors)


def test_a_view_does_not_depend_on_hidden_cards():
    from catan_ai.engine import Game
    from catan_ai.observation import Observation
    checked = 0
    for seed in range(2):
        game, bot = Game.new(list("abcd"), seed), RandomBot(seed=seed)
        while game.winner is None:
            seat = game.current
            view = Observation.from_game(game, seat)
            other = game.clone(copy_events=True)
            for s in range(4):  # same counts, different hidden cards, deck and dice
                if s != seat:
                    hand, dev = other.players[s].resources, other.players[s].development
                    kinds, n = list(hand), sum(hand.values())
                    hand.update(dict.fromkeys(kinds, 0))
                    hand[kinds[0]] = n
                    dev[:] = [("knight", turn) for _, turn in dev]
            other.deck.reverse()
            other.rng = random.Random(0)
            # The bank's stock is public in Catan, and it sets which trades are legal.
            assert replace(Observation.from_game(other, seat), actions=()) == replace(view, actions=())
            checked += 1
            game.apply(seat, bot.choose(view, seat))
    assert checked > 200


def test_history_reaches_the_bot_whole_even_after_a_crash(tmp_path):
    body = ("        assert [e['turn'] for e in view.events] == sorted(e['turn'] for e in view.events)\n"
            "        if view.turn > 3:\n            assert view.events[0]['phase'] == 'setup_settlement', 'lost history'\n"
            "            assert len(view.events) > 20, 'short history'\n"
            f"        if view.turn > 20 and not os.path.exists({str(tmp_path / 'once')!r}):\n"
            f"            open({str(tmp_path / 'once')!r}, 'w').close()\n            os._exit(1)\n"
            "        return super().choose(view, seat)")
    _, bad, _ = match(tmp_path, body)
    assert bad.faults == 1 and bad.errors == ["choose: no answer"]


def test_four_equal_bots_share_the_wins(monkeypatch):
    sides = {n: catan_table.CatanSide(RANDOM) for n in ("baseline", "candidate")}
    monkeypatch.setattr(catan_table, "_SIDES", sides)
    try:
        gains = [catan_table.play_board(seed)["gain"] for seed in range(24)]
    finally:
        for side in sides.values():
            side.stop()
    assert abs(sum(gains) / 24) < 0.15


def test_the_candidate_forgets_between_games_and_is_told_its_pace(tmp_path, monkeypatch):
    (tmp_path / "bot.py").write_text(
        "import os\nfrom catan_random_bot import RandomBot\nGAMES = []\n"
        "def make(p, seed=None):\n    GAMES.append(1)\n"
        f"    if len(GAMES) == 1 or seed is None: open({str(tmp_path / 'log')!r}, 'a').write(p + ' ' + str(os.getpid()) + ' ' + os.environ['MOVE_SECONDS'] + '\\n')\n"
        "    return RandomBot(p, seed)\n")
    os.symlink(os.path.join(TREE, "catan_ai"), tmp_path / "catan_ai")
    spec = {"tree": str(tmp_path), "factory": "bot:make"}
    monkeypatch.setattr(catan_table, "_SIDES", {})
    catan_table._init(TREE, {**spec, "policy": "opponent"}, {**spec, "policy": "candidate"}, 0.3, 1.0, 0.004)
    row = catan_table.play_board(5)
    for side in catan_table._SIDES.values():
        side.stop()
    seen = [line.split() for line in (tmp_path / "log").read_text().splitlines()]
    assert len({pid for name, pid, _ in seen if name == "candidate"}) == 4
    assert len({pid for name, pid, _ in seen if name == "opponent"}) == 1
    assert {(name, pace) for name, _, pace in seen} == {("candidate", "0.004"), ("opponent", "0.3")}
    assert min(row["decisions"].values()) > 0 and sum(row["faults"].values()) == 0
