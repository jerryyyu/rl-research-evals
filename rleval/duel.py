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
from collections.abc import Callable, Iterable, Mapping
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any, ClassVar, Generic, NotRequired, TypeAlias, TypedDict, TypeGuard, TypeVar

FIRST_ROUND = (0, 3, 5, 8)  # deal index % 10: the declaration decides the banker
LIMITS = {"new": 120.0, "observe": 5.0, "declare": 5.0, "bury": 5.0, "play": 5.0}
TARGET = 3.0  # the stated move limit; LIMITS adds slack for a busy machine before a forfeit
FALLBACK = "shengji.ai.heuristic:HeuristicBot"
SEATS = range(4)

Round: TypeAlias = Any  # the engine's round: the rules come from the --referee tree at run time
Row: TypeAlias = dict[str, object]
Answer = TypeVar("Answer")
Game = TypeVar("Game")


class SideSpec(TypedDict):
    """A side file, with its tree made absolute."""

    tree: str
    policy: str
    factory: NotRequired[str]
    env: NotRequired[dict[str, str]]


def load_side(path: str | Path) -> SideSpec:
    path = Path(path).resolve()
    side: SideSpec = json.loads(path.read_text())
    side["tree"] = str((path.parent / side["tree"]).resolve())
    return side


def is_object(value: object) -> TypeGuard[dict[str, Any]]:
    """Whether this is a JSON object."""
    return isinstance(value, dict)


def bot_seed(seed: int, seat: int) -> int:
    """A bot's own seed. Hashed, so that it does not tell the bot which deal it is playing."""
    return int.from_bytes(hashlib.sha256(f"{seed}:{seat}".encode()).digest()[:4], "big") >> 1


class BotProcess(Generic[Answer]):
    """One side's bots, in a process that runs only that side's code. By default a game has one kind of decision."""

    worker: ClassVar[str]
    factory: ClassVar[str] = "mybot:make_bot"
    kinds: ClassVar[tuple[str, ...]] = ("choose",)  # what is timed, and what limit applies to
    limits: dict[str, float]
    target: float
    key: ClassVar[str]  # where an answer holds the decision, and the JSON types it may have
    types: ClassVar[tuple[type, ...]]

    def __init__(
        self,
        spec: SideSpec,
        target: float | None = None,
        limit: float | None = None,
        pace: float | None = None,
        fresh: bool = False,  # noqa: FBT001, FBT002  every caller names it
    ) -> None:
        self.spec, self.fresh = spec, fresh
        self.target = type(self).target if target is None else target
        self.pace = pace or self.target
        self.limits = {**type(self).limits, **({} if limit is None else dict.fromkeys(self.kinds, limit))}
        self.proc: subprocess.Popen[bytes] | None = None
        self.clear()

    def clear(self) -> None:
        self.faults = 0
        self.errors: list[str] = []
        self.seconds: dict[str, list[float]] = {k: [] for k in self.kinds}

    def start(self) -> None:
        env = {k: v for k, v in os.environ.items() if not k.startswith(("SHENGJI_", "CATAN_"))}
        env.update(self.spec.get("env", {}))
        env.update(
            PYTHONPATH=str(Path(self.spec["tree"]).resolve()),
            PYTHONHASHSEED="0",
            OPENBLAS_NUM_THREADS="1",
            OMP_NUM_THREADS="1",
            MOVE_SECONDS=f"{self.pace:g}",
        )
        worker = Path(__file__).with_name(self.worker)
        self.proc = subprocess.Popen(
            [sys.executable, str(worker), self.spec.get("factory", self.factory), self.spec["policy"]],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=env,
            cwd=self.spec["tree"],
            bufsize=0,
        )
        assert self.proc.stdin and self.proc.stdout  # both are pipes
        self.stdin, self.stdout, self.buffer = self.proc.stdin, self.proc.stdout, b""
        if not (self.read(self.limits["new"]) or {}).get("ready"):
            self.stop()
            raise RuntimeError(f"bot process did not start: {self.spec['tree']}")

    def stop(self) -> None:
        if self.proc:
            self.proc.kill()
            self.proc.wait()
            self.proc = None

    def read(self, limit: float) -> dict[str, Any] | None:
        end = time.monotonic() + limit
        while b"\n" not in self.buffer:
            left = end - time.monotonic()
            if left <= 0 or not select.select([self.stdout], [], [], left)[0]:
                return None
            chunk = os.read(self.stdout.fileno(), 65536)
            if not chunk:
                return None
            self.buffer += chunk
        line, self.buffer = self.buffer.split(b"\n", 1)
        try:
            answer = json.loads(line)
        except ValueError:
            return None
        return answer if is_object(answer) else None

    def send(self, body: bytes, limit: float) -> dict[str, Any] | None:
        """The answer to one pickled request, or None if the process gave none in time. OSError if it is gone."""
        self.stdin.write(struct.pack("<I", len(body)) + body)
        return self.read(limit)

    def ask(self, kind: str, seat: object = None, **data: object) -> tuple[bool, Answer | None]:
        """(answered, decision). A lost process is restarted with the round's seeds.

        Scripts that ship with starting bots pass ``seat`` by position."""
        if seat is not None:
            data["seat"] = seat
        if kind == "new":
            self.seeds = data["seeds"]
            if self.fresh:
                self.stop()
        spent, answer = self.limits[kind], None
        try:
            if self.proc is None:
                self.start()
                if kind != "new":
                    self.ask("new", seeds=self.seeds)
                if self.proc is None:  # it died again at once
                    raise RuntimeError(f"the bot could not be made again: {self.spec['tree']}")
            body = pickle.dumps({"kind": kind, **data})
            began = time.monotonic()
            try:
                answer = self.send(body, self.limits[kind])
            finally:
                spent = time.monotonic() - began
        except OSError:
            pass  # the same as no answer
        if kind in self.seconds:
            self.seconds[kind].append(spent)
        if answer is None:
            self.fault(kind, "no answer")
            self.stop()
            return False, None
        return self.judge(kind, answer)

    def judge(self, kind: str, answer: dict[str, Any]) -> tuple[bool, Answer | None]:
        try:
            if not answer.get("ok"):
                raise ValueError(str(answer.get("error")))
            return True, self.decision(answer)
        except ValueError as exc:
            self.fault(kind, str(exc))
            return False, None

    def decision(self, answer: dict[str, Any]) -> Answer | None:
        decision = answer.get(self.key)
        if self.key in answer and type(decision) not in self.types:
            raise ValueError(f"malformed {self.key}")
        return decision

    def fault(self, kind: str, why: str) -> None:
        self.faults += 1
        if len(self.errors) < 5:
            self.errors.append(f"{kind}: {why}")

    def slowest(self) -> float | dict[str, float]:
        return round(max(self.seconds["choose"], default=0), 3)


class Side(BotProcess[list[str]]):
    """A team's two Sheng Ji bots."""

    worker, factory = "bot_worker.py", "shengji.ai.registry:make_bot"
    kinds = ("declare", "bury", "play")
    limits, target = LIMITS, TARGET

    def decision(self, answer: dict[str, Any]) -> list[str] | None:
        cards: list[object] | None = answer.get("cards")
        if cards is None:
            return None
        if type(cards) is not list or not all(isinstance(c, str) for c in cards):
            raise ValueError("malformed cards")
        return [c for c in cards if isinstance(c, str)]

    def slowest(self) -> float | dict[str, float]:
        return {k: round(max(v), 3) for k, v in self.seconds.items() if v}


def tally(sides: Mapping[str, BotProcess[Any]], **extra: object) -> Row:
    """What a row says about how each side behaved since its last clear()."""
    times = {n: [t for kind in s.seconds.values() for t in kind] for n, s in sides.items()}
    return {
        "faults": {n: s.faults for n, s in sides.items()},
        "errors": {n: s.errors for n, s in sides.items() if s.errors},
        "slowest": {n: s.slowest() for n, s in sides.items()},
        "over_target": {n: sum(t > s.target for t in times[n]) for n, s in sides.items()},
        **extra,
        "decisions": {n: len(t) for n, t in times.items()},
        "seconds": {n: round(sum(sum(v) for v in s.seconds.values()), 3) for n, s in sides.items()},
    }


def both_colours(
    seed: int, sides: Mapping[str, Answer], play: Callable[[int, Answer, Answer], tuple[float, Game]]
) -> tuple[list[float], list[Game]]:
    """One pair, in which each side moves first once. ``play`` gives the points of the side that does."""
    points, game = play(seed * 2, sides["candidate"], sides["baseline"])
    theirs, swapped = play(seed * 2 + 1, sides["baseline"], sides["candidate"])
    return [points, 1 - theirs], [game, swapped]


def match_options(
    doc: str | None, count: str, *, tree: bool = False, baseline: str | None = None
) -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=doc, formatter_class=argparse.RawDescriptionHelpFormatter)
    if tree:
        ap.add_argument("--referee", required=True, help="trusted source tree whose engine keeps the rules")
    ap.add_argument("--baseline", required=True, help=baseline)
    ap.add_argument("--candidate", required=True)
    ap.add_argument("--seed0", type=int, required=True, help="keep this secret from the agent")
    ap.add_argument(f"--{count}", type=int, required=True, dest="count", metavar=count.upper())
    ap.add_argument("--workers", type=int, default=1)
    ap.add_argument("--out", required=True)
    return ap


def play_all(
    args: argparse.Namespace,
    init: Callable[..., None],
    play: Callable[[Any], Row],
    jobs: Iterable[object],
    unit: str,
    every: int,
) -> None:
    """Write one row per job. ``init`` gets the two sides in every worker process, before its first job."""
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    sides = (load_side(args.baseline), load_side(args.candidate))
    began = time.monotonic()
    with out.open("x") as handle, ProcessPoolExecutor(args.workers, initializer=init, initargs=sides) as pool:
        for n, row in enumerate(pool.map(play, jobs), 1):
            print(json.dumps(row), file=handle, flush=True)
            if n % every == 0 or n == args.count:
                print(f"{n}/{args.count} {unit}, {time.monotonic() - began:.0f} s", file=sys.stderr)


def masked(rnd: Round, seat: int, rng: random.Random) -> Round:
    """A copy of the round with everything ``seat`` cannot see dealt again at random."""
    view = copy.copy(rnd)
    view.__dict__ = dict(rnd.__dict__)
    knows_burial = seat == rnd.banker and rnd.phase not in ("deal", "declare")
    others = [s for s in SEATS if s != seat]
    undealt: list[str] = rnd.deck[rnd._deal_pos : len(rnd.deck) - len(rnd.kitty)] if rnd.phase == "deal" else []
    hidden_kitty: list[str] = [] if knows_burial else (rnd.buried or rnd.kitty)
    pool = [c for s in others for c in rnd.hands[s]] + undealt + hidden_kitty
    pool.sort()
    rng.shuffle(pool)
    view.hands = [list(h) for h in rnd.hands]
    for s in others:
        n = len(rnd.hands[s])
        view.hands[s], pool = pool[:n], pool[n:]
    pool = pool[len(undealt) :]
    view.buried = list(rnd.buried) if knows_burial else (pool if rnd.buried else [])
    view.kitty = list(rnd.kitty) if knows_burial else ([] if rnd.buried else pool)
    # The dealt order would give every hand away. Bots use the deck only for its composition.
    view.deck = sorted(rnd.deck)
    view.rng = random.Random(rng.getrandbits(32))
    return pickle.loads(pickle.dumps(view))


def utility(points: int, attacker: bool) -> float:  # noqa: FBT001  callers outside this repository pass it by position
    """Signed levels for one team, with half a level for who deals next."""
    lost = 3 if points == 0 else 2 if points < 40 else 1
    value = (points - 80) // 40 + 0.5 if points >= 80 else -lost - 0.5
    return value if attacker else -value


@dataclass(frozen=True)
class Table:
    """A round, and who plays which seat."""

    rnd: Round
    team: list[Side]
    hide: random.Random

    def ask(self, kind: str, seat: int, **data: object) -> tuple[bool, list[str] | None]:
        return self.team[seat].ask(kind, seat=seat, round=masked(self.rnd, seat, self.hide), **data)

    def act(self, kind: str, seat: int, fallback: Callable[[Round, int], list[str]]) -> None:
        """One decision that needs cards, by the bot or else by the fallback."""
        answered, cards = self.ask(kind, seat)
        if answered and self.commit(kind, seat, cards):
            return
        getattr(self.rnd, kind)(seat, fallback(self.rnd, seat))

    def declare(self, seat: int, *, final: bool) -> None:
        if self.rnd.declare_options(seat):
            _, cards = self.ask("declare", seat, final=final)
            if cards:
                self.commit("declare", seat, cards)

    def commit(self, kind: str, seat: int, cards: list[str] | None) -> bool:
        why = "no cards"
        if cards:
            try:
                getattr(self.rnd, kind)(seat, cards)
            except Exception as exc:  # noqa: BLE001  the engine refuses an illegal action before changing state
                why = f"illegal: {type(exc).__name__}"
            else:
                return True
        self.team[seat].fault(kind, why)
        return False


def play_round(index: int, seed: int, mirror: int, sides: Mapping[str, Side], fallback_bot: str = FALLBACK) -> float:
    ranks = importlib.import_module("shengji.engine.cards").RANKS
    rank, banker = ("2", None) if index % 10 in FIRST_ROUND else (ranks[index % 13], index % 4)
    rnd: Round = importlib.import_module("shengji.engine.round").Round(rank, banker, random.Random(seed))
    team = [sides["candidate" if s % 2 == mirror else "baseline"] for s in SEATS]
    table = Table(rnd, team, random.Random(seed * 2 + mirror + 1))
    module, _, name = fallback_bot.partition(":")
    referee = getattr(importlib.import_module(module), name)()
    for side in sides.values():
        side.ask("new", seeds={s: bot_seed(seed, s) for s in SEATS if team[s] is side})
    while rnd.phase == "deal":
        table.declare(rnd.deal_next()[0], final=False)
    for seat in SEATS:
        table.declare(seat, final=True)
    rnd.finalize_declare()
    table.act("bury", rnd.banker, referee.decide_bury)
    while rnd.phase == "play":
        table.act("play", rnd.turn, referee.decide_play)
        if rnd.notice and rnd.phase == "play":
            for seat in SEATS:
                table.ask("observe", seat)
    return utility(rnd.attacker_points, attacker=rnd.banker % 2 != mirror)


_SIDES: dict[str, Side] = {}
_fallback = FALLBACK


def _init(
    referee: str,
    baseline: SideSpec,
    candidate: SideSpec,
    fallback: str = FALLBACK,
    target: float = TARGET,
    limit: float | None = None,
    pace: float | None = None,
    side: type[Side] = Side,
) -> None:
    global _fallback  # noqa: PLW0603  set once in each worker process
    _fallback = fallback
    sys.path.insert(0, str(Path(referee).resolve()))
    _SIDES.update(baseline=Side(baseline, pace=target), candidate=side(candidate, target, limit, pace, fresh=True))


def play_deal(job: tuple[int, int]) -> Row:
    index, seed = job
    for side in _SIDES.values():
        side.clear()
    levels = [play_round(index, seed, mirror, _SIDES, _fallback) for mirror in (0, 1)]
    return {"deal": seed, "levels": sum(levels) / 2, "rounds": levels, **tally(_SIDES)}


def main(init: Callable[..., None] | None = None) -> None:
    ap = match_options(__doc__, "deals", tree=True)
    ap.add_argument("--fallback", default=FALLBACK, help="module:class that moves for a faulted side")
    ap.add_argument("--target", type=float, default=TARGET, help="candidate's stated seconds per move")
    ap.add_argument("--limit", type=float, help="seconds before the candidate forfeits a move (default 5)")
    ap.add_argument("--pace", type=float, help="seconds per move to ask of the candidate (default: the target)")
    args = ap.parse_args()
    ready = partial(
        init or _init, args.referee, fallback=args.fallback, target=args.target, limit=args.limit, pace=args.pace
    )
    play_all(args, ready, play_deal, enumerate(range(args.seed0, args.seed0 + args.count)), "deals", 50)


if __name__ == "__main__":
    main()
