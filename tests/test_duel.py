"""Referee tests. Those that play need a built Sheng Ji tree: SHENGJI_SERVER=/path/to/server."""
import json
import os
import random
import sys
from collections import Counter

import pytest

from rleval import duel

TREE = os.environ.get("SHENGJI_SERVER")
needs_tree = pytest.mark.skipif(not TREE, reason="set SHENGJI_SERVER to a Sheng Ji server folder")


def test_utility_follows_the_level_brackets():
    want = {0: -3.5, 5: -2.5, 35: -2.5, 40: -1.5, 75: -1.5, 80: .5, 115: .5, 120: 1.5, 200: 3.5}
    assert {p: duel.utility(p, True) for p in want} == want
    assert all(duel.utility(p, False) == -v for p, v in want.items())


def side(tmp_path, body=None):
    spec = {"tree": TREE, "policy": "heuristic"}
    if body:
        (tmp_path / "hostile.py").write_text(body)
        spec.update(factory="hostile:make", env={"HOSTILE": "1"})
    return spec


def play(tmp_path, monkeypatch, body=None, deals=3):
    sys.path.insert(0, TREE)
    good, bad = duel.Side(side(tmp_path)), duel.Side(side(tmp_path, body))
    if body:
        real = duel.subprocess.Popen

        def popen(*args, env, **kw):
            if env.get("HOSTILE"):
                env = {**env, "PYTHONPATH": f"{tmp_path}{os.pathsep}{env['PYTHONPATH']}"}
            return real(*args, env=env, **kw)
        monkeypatch.setattr(duel.subprocess, "Popen", popen)
    try:
        sides = {"candidate": bad, "baseline": good}
        return [duel.play_round(i, 50 + i, m, sides) for i in range(deals) for m in (0, 1)], bad, good
    finally:
        good.stop()
        bad.stop()


BASE = "from shengji.ai.heuristic import HeuristicBot\nimport os, time\nclass B(HeuristicBot):\n    pass\n"


@needs_tree
def test_identical_bots_cancel_exactly(tmp_path, monkeypatch):
    levels, a, b = play(tmp_path, monkeypatch)
    assert all(levels[i] == -levels[i + 1] for i in range(0, len(levels), 2))
    assert a.faults == b.faults == 0


@needs_tree
@pytest.mark.parametrize("move", ["return ['XX']", "raise RuntimeError('x')", "os._exit(3)", "return []",
                                  "print('{\"ok\": true}'); return rnd.hands[(seat + 1) % 4][:1] * 9"])
def test_bad_moves_are_faults_and_the_round_finishes(tmp_path, monkeypatch, move):
    body = BASE + f"    def decide_play(self, rnd, seat):\n        {move}\ndef make(p, seed=None): return B()\n"
    levels, bad, good = play(tmp_path, monkeypatch, body, deals=1)
    assert len(levels) == 2 and bad.faults > 10 and good.faults == 0


@needs_tree
def test_a_stalled_bot_forfeits_the_move(tmp_path, monkeypatch):
    monkeypatch.setitem(duel.LIMITS, "bury", 0.5)
    body = BASE + "    def decide_bury(self, rnd, seat):\n        time.sleep(60)\ndef make(p, seed=None): return B()\n"
    levels, bad, good = play(tmp_path, monkeypatch, body, deals=1)
    assert len(levels) == 2 and bad.faults == 1 and good.faults == 0


@needs_tree
def test_a_seat_cannot_see_hidden_cards():
    sys.path.insert(0, TREE)
    from shengji.ai.heuristic import HeuristicBot
    from shengji.engine.round import Round
    bot, checked = HeuristicBot(), 0
    for seed in range(8):
        rnd, rng = Round("5", seed % 4, random.Random(seed)), random.Random(seed)
        while rnd.phase == "deal":
            seat, _, _ = rnd.deal_next()
            assert duel.masked(rnd, seat, rng).deck == sorted(rnd.deck)
        rnd.finalize_declare()
        rnd.bury(rnd.banker, bot.decide_bury(rnd, rnd.banker))
        while rnd.phase == "play":
            seat, view = rnd.turn, duel.masked(rnd, rnd.turn, rng)
            assert view.hands[seat] == rnd.hands[seat]
            assert [len(h) for h in view.hands] == [len(h) for h in rnd.hands]
            held = lambda r: Counter(c for h in r.hands for c in h) + Counter(r.buried)
            assert held(view) == held(rnd)
            if seat != rnd.banker:
                assert view.kitty == []
            if len(rnd.hands[seat]) > 8:
                checked += 1
                assert all(sorted(view.hands[s]) != sorted(rnd.hands[s]) for s in range(4) if s != seat)
            rnd.play(seat, bot.decide_play(rnd, seat))
    assert checked > 100


@needs_tree
def test_side_paths_are_relative_to_their_file(tmp_path):
    (tmp_path / "side.json").write_text(json.dumps({"tree": "server", "policy": "x"}))
    assert duel.load_side(tmp_path / "side.json")["tree"] == str((tmp_path / "server").resolve())


@needs_tree
def test_the_random_bot_is_always_legal():
    sys.path.insert(0, TREE)
    from shengji.ai.registry import make_bot
    from shengji.engine.cards import RANKS
    from shengji.engine.round import Round

    from rleval.random_bot import RandomBot
    for n in range(60):  # strong leads against random followers, so every follow rule comes up
        rnd = Round(RANKS[n % 13], n % 4, random.Random(n))
        bots = [RandomBot(seed=n) if s % 2 else make_bot("smart") for s in range(4)]
        while rnd.phase == "deal":
            seat, _, _ = rnd.deal_next()
            if cards := bots[seat].decide_declare(rnd, seat):
                rnd.declare(seat, cards)
        rnd.finalize_declare()
        rnd.bury(rnd.banker, bots[rnd.banker].decide_bury(rnd, rnd.banker))
        while rnd.phase == "play":
            rnd.play(rnd.turn, bots[rnd.turn].decide_play(rnd, rnd.turn))


@needs_tree
def test_a_crashing_bot_gets_the_chosen_fallback_and_its_own_clock(tmp_path, monkeypatch):
    class Counting(duel.importlib.import_module("rleval.random_bot").RandomBot):
        moves = 0

        def decide_play(self, rnd, seat):
            Counting.moves += 1
            return super().decide_play(rnd, seat)
    monkeypatch.setattr("rleval.random_bot.RandomBot", Counting)
    sys.path.insert(0, TREE)
    body = "import time\nclass B:\n    def decide_declare(self, *a, **k): return None\n" \
           "    def decide_bury(self, *a): time.sleep(60)\n    def decide_play(self, *a): raise ValueError\n" \
           "def make(p, seed=None): return B()\n"
    (tmp_path / "hostile.py").write_text(body)
    spec = {"tree": TREE, "policy": "x", "factory": "hostile:make"}
    real = duel.subprocess.Popen
    monkeypatch.setattr(duel.subprocess, "Popen", lambda *a, env, **k: real(
        *a, env={**env, "PYTHONPATH": f"{env['PYTHONPATH']}{os.pathsep}{tmp_path}"}, **k))
    bad, good = duel.Side(spec, target=0.1, limit=0.4), duel.Side(side(tmp_path))
    try:
        duel.play_round(4, 99, 0, {"candidate": bad, "baseline": good}, "rleval.random_bot:RandomBot")
        duel.play_round(4, 99, 1, {"candidate": bad, "baseline": good}, "rleval.random_bot:RandomBot")
    finally:
        good.stop()
        bad.stop()
    assert Counting.moves > 20 and good.faults == 0 and max(bad.seconds["bury"]) < 2
