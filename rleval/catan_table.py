"""Seat-rotated Catan matches: one candidate against three copies of an opponent.

    python -m rleval.catan_table --referee server --baseline opponent.json --candidate side.json \\
        --seed0 N --boards 200 --workers 8 --out runs/match.jsonl

Side files are the same as rleval.duel's. Each side runs in its own process with its own code, and is
sent only what its seat may know. The rules come from the referee tree only.

Each board is played four times, with the candidate in each seat. Its gain is its share of wins minus
0.25, the share an equal bot gets: 0 is even and +0.75 is winning every game. A game nobody wins
counts as a loss.

A late, illegal or crashed decision is a fault: the referee plays a random legal move. After
MAX_CHOICES decisions in one turn it ends the turn, so endless trade offers gain nothing.

The candidate gets a new process for every game, so nothing it remembers carries over to the replays.
Bots can read the seconds they should use per decision from MOVE_SECONDS: the target, or --pace for
the candidate.
"""

from __future__ import annotations

import importlib
import sys
from collections.abc import Callable, Mapping
from functools import partial
from pathlib import Path
from typing import Any, TypeAlias

from rleval.catan_random_bot import RandomBot
from rleval.duel import SEATS, BotProcess, Row, SideSpec, bot_seed, match_options, play_all, tally

TARGET, LIMIT = 0.3, 1.0
MAX_CHOICES, MAX_TURNS = 40, 1000

Game: TypeAlias = Any  # the engine's game: the rules come from the --referee tree at run time
Action: TypeAlias = dict[str, Any]


def observe(game: Game, seat: int) -> object:
    """What the seat may know, without the history."""
    observation = importlib.import_module("catan_ai.observation").Observation
    return observation.from_game(game, seat, include_events=False)


def events_since(game: Game, seat: int, sent: int) -> list[Action]:
    """The end of what game.observed_view_events(seat) shows, without rebuilding the whole history each time."""
    return [{**e["public"], **e["private"].get(seat, {})} for e in game.events[sent:]]


class CatanSide(BotProcess[Action]):
    worker, factory = "catan_worker.py", "catan_ai.bots:make_policy"
    limits, target = {"new": 120.0, "choose": 5.0}, TARGET
    key, types = "action", (dict,)

    def new_game(self, seeds: dict[int, int]) -> None:
        self.sent = dict.fromkeys(seeds, 0)
        self.ask("new", seeds=seeds)

    def choose(self, game: Game, seat: int) -> tuple[bool, Action | None]:
        if self.proc is None:  # a restarted process has lost the history
            self.sent = dict.fromkeys(self.sent, 0)
        events = events_since(game, seat, self.sent[seat])
        self.sent[seat] = len(game.events)
        return self.ask("choose", seat=seat, view=observe(game, seat), events=events)


def play(game: Game, decide: Callable[[int], None], endless: Callable[[int], None] | None = None) -> None:
    """Play a new game to its end. ``endless`` hears of a seat whose turn is ended for it."""
    turn, choices = 0, 0
    while game.winner is None and game.turn < MAX_TURNS:
        seat = game.current
        choices = choices + 1 if game.turn == turn else 0
        turn = game.turn
        legal = game.legal_actions(seat)
        if len(legal) == 1 and game.phase != "actions":  # nothing to decide; trades need no legal entry
            game.apply(seat, legal[0])
        elif choices > MAX_CHOICES and game.phase == "actions":
            if endless:
                endless(seat)
            game.apply(seat, {"type": "end_turn"})
        else:
            decide(seat)


def play_game(seed: int, seat: int, sides: Mapping[str, CatanSide]) -> int | None:
    """The winning seat, with the candidate in ``seat``."""
    game: Game = importlib.import_module("catan_ai.engine").Game.new([f"P{s}" for s in SEATS], seed)
    referee = RandomBot(seed=seed)
    team = ["candidate" if s == seat else "baseline" for s in SEATS]
    for name, side in sides.items():
        side.new_game({s: bot_seed(seed, s) for s in SEATS if team[s] == name})

    def endless(actor: int) -> None:
        sides[team[actor]].fault("choose", "too many decisions in one turn")

    def decide(actor: int) -> None:
        side = sides[team[actor]]
        answered, action = side.choose(game, actor)
        if answered:
            try:
                game.apply(actor, action)
            except Exception as exc:  # noqa: BLE001  the engine refuses an illegal action before changing state
                side.fault("choose", f"illegal: {type(exc).__name__}: {exc}"[:200])
            else:
                return
        game.apply(actor, referee.choose(observe(game, actor), actor))

    play(game, decide, endless)
    return game.winner


_SIDES: dict[str, CatanSide] = {}


def _init(
    referee: str,
    baseline: SideSpec,
    candidate: SideSpec,
    target: float,
    limit: float,
    pace: float | None = None,
    side: type[CatanSide] = CatanSide,
) -> None:
    sys.path.insert(0, str(Path(referee).resolve()))
    _SIDES.update(baseline=CatanSide(baseline, pace=target), candidate=side(candidate, target, limit, pace, fresh=True))


def play_board(seed: int) -> Row:
    for side in _SIDES.values():
        side.clear()
    winners = [play_game(seed, seat, _SIDES) for seat in SEATS]
    gain = sum(w == s for s, w in enumerate(winners)) / 4 - 0.25
    return {"deal": seed, "gain": gain, "winners": winners, **tally(_SIDES)}


def main(init: Callable[..., None] | None = None) -> None:
    ap = match_options(__doc__, "boards", tree=True, baseline="the opponent; three copies play")
    ap.add_argument("--target", type=float, default=TARGET, help="candidate's stated seconds per decision")
    ap.add_argument("--limit", type=float, default=LIMIT, help="seconds before the candidate forfeits one")
    ap.add_argument("--pace", type=float, help="seconds per decision to ask of the candidate (default: the target)")
    args = ap.parse_args()
    ready = partial(init or _init, args.referee, target=args.target, limit=args.limit, pace=args.pace)
    play_all(args, ready, play_board, range(args.seed0, args.seed0 + args.count), "boards", 50)


if __name__ == "__main__":
    main()
