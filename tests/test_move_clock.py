"""The clock of chess_clock and duel_clock, with a stand-in for the bot's process."""
import sys

import pytest

from rleval import duel, duel_clock, move_clock


class Bot:
    def __init__(self):
        self.seconds, self.errors = {"choose": []}, []

    def ask(self, kind, seat=None, took=0.0, crash=False, **data):
        if crash:
            self.ask("new")  # as duel.Side does when it has to restart a bot
        if kind == "choose":
            self.seconds[kind].append(took)
        return True, "e2e4"

    def fault(self, kind, why):
        self.errors.append(f"{kind}: {why}")


class Clocked(move_clock.MoveClock, Bot):
    BANK, STEP, TIMED = 3.0, 1.0, ("choose",)


@pytest.fixture
def side():
    side = Clocked()
    side.ask("new")
    return side


def test_a_bot_that_takes_its_second_never_runs_out(side):
    assert all(side.ask("choose", took=0.95)[0] for _ in range(200))
    assert not side.errors


def test_thinking_longer_every_move_runs_out_of_time(side):
    answers = [side.ask("choose", took=1.5)[0] for _ in range(50)]
    assert all(answers[:6]) and not any(answers[6:7])
    assert len(side.errors) == answers.count(False) and "out of time" in side.errors[0]


def test_an_empty_clock_is_not_in_debt_and_a_new_game_fills_it(side):
    assert not side.ask("choose", took=10)[0]
    assert side.ask("choose", took=0.9)[0]
    assert not side.ask("choose", took=1.9)[0]
    side.ask("new")
    assert side.ask("choose", took=1.9)[0]


def test_crashing_does_not_fill_the_clock(side):
    assert not side.ask("choose", took=10)[0]
    assert not side.ask("choose", took=1.9, crash=True)[0]
    assert not side.deciding


def test_duels_put_only_the_candidate_on_the_clock(monkeypatch):
    monkeypatch.setattr(duel, "_SIDES", {})
    monkeypatch.setattr(sys, "path", list(sys.path))
    side = {"tree": ".", "policy": "x"}
    duel_clock._init(".", side, side, target=1.0, limit=2.0, pace=1.0)
    assert type(duel._SIDES["baseline"]) is duel.Side
    ours = duel._SIDES["candidate"]
    assert isinstance(ours, duel_clock.ClockSide) and ours.fresh and ours.limits["play"] == 2.0


def test_chess_puts_only_the_candidate_on_the_clock(monkeypatch):
    pytest.importorskip("chess")
    from rleval import chess_clock, chess_match
    monkeypatch.setattr(chess_match, "_SIDES", {})
    side = {"tree": ".", "policy": "x"}
    chess_clock._init(side, side)
    assert type(chess_match._SIDES["baseline"]) is chess_match.ChessSide
    assert isinstance(chess_match._SIDES["candidate"], chess_clock.ClockSide)
    assert chess_match._SIDES["candidate"].limits["choose"] == chess_match.LIMIT


@pytest.mark.parametrize("kind_of_side", [duel.Side, duel_clock.ClockSide])
def test_the_seat_can_be_given_by_position_or_by_name(tmp_path, kind_of_side):
    """Training scripts in the starting bots, which are not in this repository, give it by position."""
    (tmp_path / "mybot.py").write_text(
        "class Bot:\n    def decide_play(self, rnd, seat): return [f'{seat} {rnd}']\n"
        "def make_bot(policy, seed): return Bot()\n")
    side = kind_of_side({"tree": str(tmp_path), "policy": "x", "factory": "mybot:make_bot"})
    try:
        assert side.ask("new", seeds={0: 1, 2: 3})[0]
        assert side.ask("play", 0, round="r") == (True, ["0 r"])
        assert side.ask("play", seat=2, round="r") == (True, ["2 r"])
    finally:
        side.stop()
