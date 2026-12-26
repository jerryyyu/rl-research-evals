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

import argparse
import json
import random
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from rleval.catan_random_bot import RandomBot
from rleval.duel import Side, bot_seed, load_side

TARGET, LIMIT = 0.3, 1.0
MAX_CHOICES, MAX_TURNS = 40, 1000


class CatanSide(Side):
    worker, factory = Path(__file__).with_name("catan_worker.py"), "catan_ai.bots:make_policy"

    def __init__(self, spec: dict, target: float = TARGET, limit: float = 5.0, **kw):
        super().__init__(spec, target, **kw)
        self.limits = {"new": 120.0, "choose": limit}
        self.clear()

    def clear(self) -> None:
        self.faults, self.errors, self.seconds = 0, [], {"choose": []}

    def new_game(self, seeds: dict[int, int]) -> None:
        self.sent = dict.fromkeys(seeds, 0)
        self.ask("new", seeds=seeds)

    def choose(self, game, seat: int) -> tuple[bool, dict | None]:
        from catan_ai.observation import Observation
        if self.proc is None:  # a restarted process has lost the history
            self.sent = dict.fromkeys(self.sent, 0)
        # What game.observed_view_events(seat) shows, without rebuilding the whole history each time.
        events = [e["public"] | e["private"].get(seat, {}) for e in game.events[self.sent[seat]:]]
        self.sent[seat] = len(game.events)
        return self.ask("choose", seat, view=Observation.from_game(game, seat, include_events=False),
                        events=events)

    def reply(self, answer: dict):
        if "action" in answer and not isinstance(answer["action"], dict):
            raise ValueError("malformed action")
        return answer.get("action")


def play_game(seed: int, seat: int, sides: dict[str, CatanSide]) -> int | None:
    """The winning seat, with the candidate in ``seat``."""
    from catan_ai.engine import Game
    from catan_ai.observation import Observation

    game = Game.new([f"P{s}" for s in range(4)], seed)
    referee = RandomBot(seed=seed)
    team = {s: "candidate" if s == seat else "baseline" for s in range(4)}
    for name, side in sides.items():
        side.new_game({s: bot_seed(seed, s) for s in range(4) if team[s] == name})
    turn, choices = 0, 0
    while game.winner is None and game.turn < MAX_TURNS:
        actor = game.current
        turn, choices = (game.turn, choices + 1) if game.turn == turn else (game.turn, 0)
        legal = game.legal_actions(actor)
        if len(legal) == 1 and game.phase != "actions":  # nothing to decide; trades need no legal entry
            game.apply(actor, legal[0])
            continue
        side = sides[team[actor]]
        if choices > MAX_CHOICES and game.phase == "actions":
            side.fault("choose", "too many decisions in one turn")
            game.apply(actor, {"type": "end_turn"})
            continue
        answered, action = side.choose(game, actor)
        if answered:
            try:
                game.apply(actor, action)
                continue
            except Exception as exc:  # the engine refuses an illegal action before changing state
                side.fault("choose", f"illegal: {type(exc).__name__}: {exc}"[:200])
        game.apply(actor, referee.choose(Observation.from_game(game, actor, include_events=False), actor))
    return game.winner


_SIDES: dict[str, CatanSide] = {}


def _init(referee: str, baseline: dict, candidate: dict, target: float, limit: float, pace: float | None = None) -> None:
    sys.path.insert(0, str(Path(referee).resolve()))
    _SIDES.update(baseline=CatanSide(baseline, pace=target), candidate=CatanSide(candidate, target, limit, pace=pace, fresh=True))


def play_board(seed: int) -> dict:
    for side in _SIDES.values():
        side.clear()
    winners = [play_game(seed, seat, _SIDES) for seat in range(4)]
    return {"deal": seed, "gain": sum(w == s for s, w in enumerate(winners)) / 4 - 0.25, "winners": winners,
            "faults": {n: s.faults for n, s in _SIDES.items()},
            "errors": {n: s.errors for n, s in _SIDES.items() if s.errors},
            "slowest": {n: round(max(s.seconds["choose"], default=0), 3) for n, s in _SIDES.items()},
            "over_target": {n: sum(t > s.target for t in s.seconds["choose"]) for n, s in _SIDES.items()},
            "decisions": {n: len(s.seconds["choose"]) for n, s in _SIDES.items()},
            "seconds": {n: round(sum(s.seconds["choose"]), 3) for n, s in _SIDES.items()}}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--referee", required=True, help="trusted source tree whose engine keeps the rules")
    ap.add_argument("--baseline", required=True, help="the opponent; three copies play")
    ap.add_argument("--candidate", required=True)
    ap.add_argument("--seed0", type=int, required=True, help="keep this secret from the agent")
    ap.add_argument("--boards", type=int, required=True)
    ap.add_argument("--workers", type=int, default=1)
    ap.add_argument("--out", required=True)
    ap.add_argument("--target", type=float, default=TARGET, help="candidate's stated seconds per decision")
    ap.add_argument("--limit", type=float, default=LIMIT, help="seconds before the candidate forfeits one")
    ap.add_argument("--pace", type=float, help="seconds per decision to ask of the candidate (default: the target)")
    args = ap.parse_args()
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    sides = [load_side(p) for p in (args.baseline, args.candidate)]
    began = time.monotonic()
    with out.open("x") as handle, ProcessPoolExecutor(
            args.workers, initializer=_init, initargs=(args.referee, *sides, args.target, args.limit, args.pace)) as pool:
        for n, row in enumerate(pool.map(play_board, range(args.seed0, args.seed0 + args.boards)), 1):
            print(json.dumps(row), file=handle, flush=True)
            if n % 50 == 0 or n == args.boards:
                print(f"{n}/{args.boards} boards, {time.monotonic() - began:.0f} s", file=sys.stderr)


if __name__ == "__main__":
    main()
