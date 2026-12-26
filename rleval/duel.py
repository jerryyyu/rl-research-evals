"""Paired, seat-swapped duels between two Sheng Ji source trees.

    python -m rleval.duel --referee R45/server --baseline base.json --candidate cand.json \\
        --seed0 N --deals 3920 --workers 8 --out runs/duel.jsonl

A side file is {"tree", "policy", "env", "factory"?}; its tree is relative to the file. Each side runs in its own process with its own
code, so a submission can change anything in its tree. The rules come from the referee tree only.

Each deal is played twice with the sides swapped. A side sees a round in which every card its seat
cannot know has been reshuffled, so reading an opponent's hand or the deck gains nothing.

A late, illegal or crashed decision is a fault: the referee plays the --fallback bot's move, by
default the rule-based bot's. --target and --limit change the candidate's clock only.

The candidate gets a new process for every round, so nothing it remembers carries over to the replay.
Bots can read the seconds they should use per move from MOVE_SECONDS: the target, or --pace for the
candidate. The forfeit limit stays the same.

A deal's result is the candidate's signed level utility, averaged over its two rounds.

Run submissions in a container without network access. The process split protects the referee's
data; it is not a security sandbox.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import importlib
import json
import os
import pickle
import random
import select
import struct
import subprocess
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

FIRST_ROUND = (0, 3, 5, 8)  # deal index % 10: the declaration decides the banker
WORKER = Path(__file__).with_name("bot_worker.py")
LIMITS = {"new": 120.0, "observe": 5.0, "declare": 5.0, "bury": 5.0, "play": 5.0}
KINDS = ("declare", "bury", "play")
TARGET = 3.0  # the stated move limit; LIMITS adds slack for a busy machine before a forfeit
FALLBACK = "shengji.ai.heuristic:HeuristicBot"


def load_side(path: str | Path) -> dict:
    path = Path(path).resolve()
    side = json.loads(path.read_text())
    return {**side, "tree": str((path.parent / side["tree"]).resolve())}


def bot_seed(seed: int, seat: int) -> int:
    """A bot's own seed. Hashed, so that it does not tell the bot which deal it is playing."""
    return int.from_bytes(hashlib.sha256(f"{seed}:{seat}".encode()).digest()[:4], "big") >> 1


class Side:
    worker, factory = WORKER, "shengji.ai.registry:make_bot"

    def __init__(self, spec: dict, target: float = TARGET, limit: float | None = None,
                 pace: float | None = None, fresh: bool = False):
        self.pace, self.fresh = pace or target, fresh
        self.spec, self.proc, self.faults, self.errors = spec, None, 0, []
        self.target = target
        self.limits = LIMITS if limit is None else {**LIMITS, **{k: limit for k in KINDS}}
        self.seconds = {k: [] for k in KINDS}

    def start(self) -> None:
        env = {k: v for k, v in os.environ.items() if not k.startswith(("SHENGJI_", "CATAN_"))}
        env.update(self.spec.get("env", {}))
        env.update(PYTHONPATH=str(Path(self.spec["tree"]).resolve()), PYTHONHASHSEED="0",
                   OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1", MOVE_SECONDS=f"{self.pace:g}")
        self.proc = subprocess.Popen(
            [sys.executable, str(self.worker), self.spec.get("factory", self.factory),
             self.spec["policy"]],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env,
            cwd=self.spec["tree"], bufsize=0)
        self.buffer = b""
        if not (self._read(self.limits["new"]) or {}).get("ready"):
            self.stop()
            raise RuntimeError(f"bot process did not start: {self.spec['tree']}")

    def stop(self) -> None:
        if self.proc:
            self.proc.kill()
            self.proc.wait()
            self.proc = None

    def _read(self, limit: float) -> dict | None:
        end = time.monotonic() + limit
        fd = self.proc.stdout.fileno()
        while b"\n" not in self.buffer:
            left = end - time.monotonic()
            if left <= 0 or not select.select([fd], [], [], left)[0]:
                return None
            chunk = os.read(fd, 65536)
            if not chunk:
                return None
            self.buffer += chunk
        line, self.buffer = self.buffer.split(b"\n", 1)
        try:
            answer = json.loads(line)
        except ValueError:
            return None
        return answer if isinstance(answer, dict) else None

    def ask(self, kind: str, seat: int | None = None, **data) -> tuple[bool, list[str] | None]:
        """(answered, cards). A lost process is restarted with the round's seeds."""
        if kind == "new":
            self.seeds = data["seeds"]
            if self.fresh:
                self.stop()
        try:
            if self.proc is None:
                self.start()
                if kind != "new":
                    self.ask("new", seeds=self.seeds)
            body = pickle.dumps({"kind": kind, "seat": seat, **data})
            began = time.monotonic()
            self.proc.stdin.write(struct.pack("<I", len(body)) + body)
            answer = self._read(self.limits[kind])
        except OSError:
            answer = None
        if kind in self.seconds:
            self.seconds[kind].append(time.monotonic() - began if self.proc else self.limits[kind])
        if answer is None:
            self.fault(kind, "no answer")
            self.stop()
            return False, None
        if not answer.get("ok"):
            self.fault(kind, str(answer.get("error")))
            return False, None
        try:
            return True, self.reply(answer)
        except ValueError as exc:
            self.fault(kind, str(exc))
            return False, None

    def reply(self, answer: dict):
        cards = answer.get("cards")
        if cards is not None and not (isinstance(cards, list) and all(isinstance(c, str) for c in cards)):
            raise ValueError("malformed cards")
        return cards

    def fault(self, kind: str, why: str) -> None:
        self.faults += 1
        if len(self.errors) < 5:
            self.errors.append(f"{kind}: {why}")


def masked(rnd, seat: int, rng: random.Random):
    """A copy of the round with everything ``seat`` cannot see dealt again at random."""
    view = copy.copy(rnd)
    view.__dict__ = dict(rnd.__dict__)
    knows_burial = seat == rnd.banker and rnd.phase not in ("deal", "declare")
    others = [s for s in range(4) if s != seat]
    undealt = rnd.deck[rnd._deal_pos:len(rnd.deck) - len(rnd.kitty)] if rnd.phase == "deal" else []
    hidden_kitty = [] if knows_burial else (rnd.buried or rnd.kitty)
    pool = [c for s in others for c in rnd.hands[s]] + list(undealt) + list(hidden_kitty)
    pool.sort()
    rng.shuffle(pool)
    hands = [list(h) for h in rnd.hands]
    for s in others:
        n = len(hands[s])
        hands[s], pool = pool[:n], pool[n:]
    pool = pool[len(undealt):]
    view.hands = hands
    view.buried = list(rnd.buried) if knows_burial else (pool if rnd.buried else [])
    view.kitty = list(rnd.kitty) if knows_burial else ([] if rnd.buried else pool)
    # The dealt order would give every hand away. Bots use the deck only for its composition.
    view.deck = sorted(rnd.deck)
    view.rng = random.Random(rng.getrandbits(32))
    return pickle.loads(pickle.dumps(view))


def utility(points: int, attacker: bool) -> float:
    """Signed levels for one team, with half a level for who deals next."""
    if points >= 80:
        value = (points - 80) // 40 + 0.5
    else:
        value = -(3 if points == 0 else 2 if points < 40 else 1) - 0.5
    return value if attacker else -value


def play_round(index: int, seed: int, mirror: int, sides: dict[str, Side],
               fallback_bot: str = FALLBACK) -> float:
    from shengji.engine.cards import RANKS
    from shengji.engine.round import Round

    rank, banker = ("2", None) if index % 10 in FIRST_ROUND else (RANKS[index % 13], index % 4)
    rnd = Round(rank, banker, random.Random(seed))
    team = {s: "candidate" if s % 2 == mirror else "baseline" for s in range(4)}
    hide = random.Random(seed * 2 + mirror + 1)
    module, _, name = fallback_bot.partition(":")
    referee = getattr(importlib.import_module(module), name)()
    for name, side in sides.items():
        side.ask("new", seeds={s: bot_seed(seed, s) for s in range(4) if team[s] == name})

    def act(kind: str, seat: int, commit, fallback, **data) -> None:
        side = sides[team[seat]]
        answered, cards = side.ask(kind, seat, round=masked(rnd, seat, hide), **data)
        if answered and (cards or kind == "declare"):
            if not cards:
                return
            try:
                return commit(seat, cards)
            except Exception as exc:  # the engine refuses an illegal action before changing state
                side.fault(kind, f"illegal: {type(exc).__name__}")
        elif answered:
            side.fault(kind, "no cards")
        cards = fallback()
        if cards:
            commit(seat, cards)

    while rnd.phase == "deal":
        seat, _, _ = rnd.deal_next()
        if rnd.declare_options(seat):
            act("declare", seat, rnd.declare, lambda: None, final=False)
    for seat in range(4):
        if rnd.declare_options(seat):
            act("declare", seat, rnd.declare, lambda: None, final=True)
    rnd.finalize_declare()
    act("bury", rnd.banker, rnd.bury, lambda: referee.decide_bury(rnd, rnd.banker))
    while rnd.phase == "play":
        seat = rnd.turn
        act("play", seat, rnd.play, lambda: referee.decide_play(rnd, seat))
        if rnd.notice and rnd.phase == "play":
            for s in range(4):
                sides[team[s]].ask("observe", s, round=masked(rnd, s, hide))
    return utility(rnd.attacker_points, attacker=rnd.banker % 2 != mirror)


_SIDES: dict[str, Side] = {}
_FALLBACK = FALLBACK


def _init(referee: str, baseline: dict, candidate: dict, fallback: str = FALLBACK,
          target: float = TARGET, limit: float | None = None, pace: float | None = None) -> None:
    global _FALLBACK
    _FALLBACK = fallback
    sys.path.insert(0, str(Path(referee).resolve()))
    _SIDES.update(baseline=Side(baseline, pace=target), candidate=Side(candidate, target, limit, pace, fresh=True))


def play_deal(job: tuple[int, int]) -> dict:
    index, seed = job
    for side in _SIDES.values():
        side.faults, side.errors, side.seconds = 0, [], {k: [] for k in KINDS}
    levels = [play_round(index, seed, mirror, _SIDES, _FALLBACK) for mirror in (0, 1)]
    return {"deal": seed, "levels": sum(levels) / 2, "rounds": levels,
            "faults": {n: s.faults for n, s in _SIDES.items()},
            "errors": {n: s.errors for n, s in _SIDES.items() if s.errors},
            "slowest": {n: {k: round(max(v), 3) for k, v in s.seconds.items() if v}
                        for n, s in _SIDES.items()},
            "over_target": {n: sum(t > s.target for v in s.seconds.values() for t in v)
                            for n, s in _SIDES.items()},
            "decisions": {n: sum(len(v) for v in s.seconds.values()) for n, s in _SIDES.items()},
            "seconds": {n: round(sum(sum(v) for v in s.seconds.values()), 3) for n, s in _SIDES.items()}}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--referee", required=True, help="trusted source tree whose engine keeps the rules")
    ap.add_argument("--baseline", required=True)
    ap.add_argument("--candidate", required=True)
    ap.add_argument("--seed0", type=int, required=True, help="keep this secret from the agent")
    ap.add_argument("--deals", type=int, required=True)
    ap.add_argument("--workers", type=int, default=1)
    ap.add_argument("--out", required=True)
    ap.add_argument("--fallback", default=FALLBACK, help="module:class that moves for a faulted side")
    ap.add_argument("--target", type=float, default=TARGET, help="candidate's stated seconds per move")
    ap.add_argument("--limit", type=float, help="seconds before the candidate forfeits a move (default 5)")
    ap.add_argument("--pace", type=float, help="seconds per move to ask of the candidate (default: the target)")
    args = ap.parse_args()
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    sides = [load_side(p) for p in (args.baseline, args.candidate)]
    jobs = [(i, args.seed0 + i) for i in range(args.deals)]
    began = time.monotonic()
    with out.open("x") as handle, ProcessPoolExecutor(
            args.workers, initializer=_init, initargs=(args.referee, *sides, args.fallback, args.target, args.limit, args.pace)) as pool:
        for n, row in enumerate(pool.map(play_deal, jobs), 1):
            print(json.dumps(row), file=handle, flush=True)
            if n % 50 == 0 or n == len(jobs):
                print(f"{n}/{len(jobs)} deals, {time.monotonic() - began:.0f} s", file=sys.stderr)


if __name__ == "__main__":
    main()
