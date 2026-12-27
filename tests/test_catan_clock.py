"""The Catan clock, with a stand-in for the bot's process."""
import pytest

from rleval import catan_clock, catan_table


@pytest.fixture
def side(monkeypatch):
    def choose(self, game, seat):
        self.seconds["choose"].append(game)  # the stand-in game is the time to take
        return True, {"type": "end_turn"}
    monkeypatch.setattr(catan_table.CatanSide, "choose", choose)
    monkeypatch.setattr(catan_table.CatanSide, "new_game", lambda self, seeds: None)
    side = catan_clock.ClockSide({"tree": ".", "policy": "x"})
    side.new_game({0: 1})
    return side


def test_a_quick_bot_may_sometimes_think_longer(side):
    assert all(side.choose(0.2 if i % 40 == 0 else 0.006, 0)[0] for i in range(400))
    assert side.faults == 0


def test_a_slow_bot_runs_out_of_time(side):
    answers = [side.choose(0.03, 0)[0] for _ in range(200)]
    assert all(answers[:40]) and not any(answers[60:])
    assert side.faults == answers.count(False) and "out of time" in side.errors[0]


def test_a_new_game_starts_with_a_full_clock(side):
    assert not side.choose(2.0, 0)[0]
    assert not side.choose(0.5, 0)[0]  # the clock is empty, but not in debt
    assert side.choose(0.005, 0)[0]
    side.new_game({0: 2})
    assert side.choose(0.9, 0)[0]
