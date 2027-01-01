"""How much faster is a sped-up Sheng Ji bot, and does it still choose the same cards?

    python -m rleval.speed --referee BASE/server --baseline BASE/side.json --candidate side.json \\
        --seed0 N --rounds 10 --workers 4 --out speed.jsonl
    python -m rleval.speed --summarize speed.jsonl

The original plays whole rounds against itself. Both versions are then asked for every one of those plays,
one round at a time, taking turns on one processor core. After each answer the round continues with the
original's play, so one difference does not lead to others.

Cards: the answer must match the original's at every position that counts. ``--steady`` names side files of the
same bot with a little noise added to its networks. A position where one of them chooses other cards is too close
to call and does not count.

Time: from the first request of a round to the last answer. All processor time used anywhere on the
machine in between counts, so helpers on other cores or in the background gain nothing. Starting a bot is
not timed, but has a limit. Run it on an otherwise idle machine, or use ``--shared`` for wall time alone.
"""

from __future__ import annotations

import argparse
import contextlib
import ctypes
import importlib
import json
import math
import os
import pickle
import random
import signal
import statistics
import sys
import time
from collections.abc import Callable, Iterable, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeAlias

from .duel import SEATS, BotProcess, Round, Row, Side, SideSpec, bot_seed, load_side, masked

START_LIMIT = 10.0  # seconds a bot may take to start and load its files
ANSWER_LIMIT = 60.0
TICK = os.sysconf("SC_CLK_TCK")
LIBC = ctypes.CDLL(None, use_errno=True)

Step: TypeAlias = dict[str, Any]  # "body", the pickled request; the original's answer under Game.key; "counts"; "kind"
Job: TypeAlias = tuple[int, str | None, SideSpec, list[SideSpec]]  # seed, rules, the original, its noisy copies


def busy() -> float:
    """Processor seconds used so far by everything on this machine."""
    with open("/proc/stat") as f:
        user, nice, system, _, _, irq, soft = map(int, f.readline().split()[1:8])
    return (user + nice + system + irq + soft) / TICK


def descendants() -> list[int]:
    parents: dict[int, int] = {}
    for name in filter(str.isdigit, os.listdir("/proc")):
        with contextlib.suppress(OSError, IndexError, ValueError):  # it ended while we looked
            parents[int(name)] = int(Path(f"/proc/{name}/stat").read_text().rsplit(")", 1)[1].split()[1])
    found, new = list[int](), [os.getpid()]
    while new:
        new = [p for p, parent in parents.items() if parent in new]
        found += new
    return found


def clear() -> None:
    """End everything a bot left running, so that it cannot slow down the other bot."""
    while left := descendants():
        for pid in left:
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, signal.SIGKILL)
        with contextlib.suppress(ChildProcessError):
            while os.waitpid(-1, os.WNOHANG)[0]:
                pass
        time.sleep(0.01)


@dataclass(frozen=True)
class Game:
    """How to time one kind of bot."""

    side: Callable[[SideSpec], BotProcess[Any]]  # allows ANSWER_LIMIT for a decision
    seeds: Callable[[int], object]  # what the side is started with
    key: str  # where a step holds the original's answer
    script: Callable[[Job], list[Step]]  # one game played by the original: every request, its answer, whether it counts
    same: Callable[[Any], object] = lambda decision: decision  # answers that mean the same become equal

    def start(self, spec: SideSpec, seed: int) -> BotProcess[Any]:
        side = self.side(spec)
        side.ask("new", seeds=self.seeds(seed))
        return side

    def step(self, sides: Sequence[BotProcess[Any]], kind: str, **request: object) -> tuple[Any, Step]:
        """The original's decision, and the step that asks for it again. The noisy copies say whether it counts."""
        answers = [side.ask(kind, **request) for side in sides]
        if not all(ok for ok, _ in answers):
            raise RuntimeError(f"the original failed: {[s.errors for s in sides]}")
        first, *others = [self.same(a) for _, a in answers]
        body = pickle.dumps({"kind": kind, **request})
        return answers[0][1], {"kind": kind, "body": body, self.key: first, "counts": all(a == first for a in others)}

    def replay(self, spec: SideSpec, seed: int, steps: list[Step], core: int, rest: set[int], shared: bool) -> Row:  # noqa: FBT001
        """Ask one bot for every decision of a game. A lost bot has no answers from then on."""
        side = self.side(spec)
        side.limits["new"] = 2 * START_LIMIT
        os.sched_setaffinity(0, {core})  # the bot inherits this
        started = time.monotonic()
        try:
            ready = side.ask("new", seeds=self.seeds(seed))[0]
        except RuntimeError:
            ready = False
        finally:
            os.sched_setaffinity(0, rest)
        loading = time.monotonic() - started
        wall, used, answers = 0.0, 0.0, list[object]()
        if ready:
            wall, used = time.monotonic(), busy()
            answers = list(self.answers(side, steps))
            wall, used = time.monotonic() - wall, busy() - used
        side.stop()
        clear()
        answers += [None] * (len(steps) - len(answers))
        scored = [(s, a == s[self.key]) for s, a in zip(steps, answers, strict=True) if decides(s)]
        return {
            "seconds": wall if shared else max(wall, used),
            "wall": wall,
            "processor": used,
            "loading": loading,
            "same": sum(ok for _, ok in scored),
            "wrong": [i for i, (s, ok) in enumerate(scored) if s.get("counts", True) and not ok],
        }

    def answers(self, side: BotProcess[Any], steps: list[Step]) -> Iterable[object]:
        for step in steps:
            kind = step.get("kind", "choose")
            try:
                answer = side.send(step["body"], side.limits[kind])
            except OSError:
                return
            if answer is None:
                return
            yield self.same(side.judge(kind, answer)[1])

    def measure(
        self,
        seeds: Sequence[int],
        tree: str | Path | None,
        baseline: SideSpec,
        candidate: SideSpec,
        steady: list[SideSpec],
        workers: int,
        shared: bool = False,  # noqa: FBT001, FBT002
        show: Callable[[Row], object] = len,
    ) -> list[Row]:
        LIBC.prctl(36, 1, 0, 0, 0)  # programs that a bot leaves behind come back to us
        LIBC.prctl(4, 0, 0, 0, 0)  # a bot cannot read our memory, which holds the answers
        cores = sorted(os.sched_getaffinity(0))
        core, rest = cores[-1], set(cores[:-1]) or set(cores)
        with ProcessPoolExecutor(workers) as pool:
            jobs: list[Job] = [(s, tree and str(tree), baseline, steady) for s in seeds]
            scripts = list(pool.map(self.script, jobs))
        rows: list[Row] = []
        for i, (seed, steps) in enumerate(zip(seeds, scripts, strict=True)):
            pair = [("baseline", baseline), ("candidate", candidate)]
            taken = {
                n: self.replay(spec, seed, steps, core, rest, shared) for n, spec in (pair if i % 2 else pair[::-1])
            }
            plays = [s for s in steps if decides(s)]
            rows.append({"round": i, "plays": len(plays), "counted": sum(s["counts"] for s in plays), **taken})
            show(rows[-1])
        return rows

    def main(self, doc: str | None, count: str = "games", default: int = 10, *, tree: bool = False) -> None:
        p = argparse.ArgumentParser(description=doc, formatter_class=argparse.RawDescriptionHelpFormatter)
        if tree:
            p.add_argument("--referee", help="source tree with the rules")
        p.add_argument("--baseline", help="the original's side file")
        p.add_argument("--candidate")
        if tree:
            p.add_argument(
                "--steady", action="append", default=[], help="the original with a little noise; may be repeated"
            )
        p.add_argument("--seed0", type=int, default=0)
        p.add_argument(f"--{count}", type=int, default=default, dest="count", metavar=count.upper())
        workers = f"processes that play the {count} first; timing always uses one core"
        p.add_argument("--workers", type=int, default=1, help=workers)
        p.add_argument("--shared", action="store_true", help="the machine is doing other work: time by the clock alone")
        p.add_argument("--out")
        p.add_argument("--summarize", metavar="ROWS")
        p.add_argument("--reference", type=float, help="the speed-up that scores 1")
        p.add_argument("--claim", type=float)
        a = p.parse_args()
        if a.summarize:
            rows = [json.loads(line) for line in Path(a.summarize).read_text().splitlines()]
            print(json.dumps(summary(rows, a.reference, a.claim), indent=1))
            return
        seeds = [random.Random(f"{a.seed0}:{i}").getrandbits(48) for i in range(a.count)]
        rules = Path(a.referee).resolve() if tree else None
        steady = [load_side(s) for s in a.steady] if tree else []
        with open(a.out, "w") as f:

            def show(row: Row) -> None:
                print(json.dumps(row), file=f, flush=True)

            self.measure(seeds, rules, load_side(a.baseline), load_side(a.candidate), steady, a.workers, a.shared, show)


def decides(step: Step) -> bool:
    """Telling a bot what happened takes time, but asks for no decision."""
    return step.get("kind") != "observe"


def summary(rows: list[dict[str, Any]], reference: float | None = None, claim: float | None = None) -> Row:
    """The median speed-up over rounds. With ``reference``, the score is 0 at the original's speed and 1 at the reference's."""
    plays, counted = sum(r["plays"] for r in rows), sum(r["counted"] for r in rows)
    wrong = sum(len(r["candidate"]["wrong"]) for r in rows)
    slow = max(r["candidate"]["loading"] for r in rows)
    out: dict[str, Any] = {
        "rounds": len(rows),
        "plays": plays,
        "counted": counted,
        "wrong": wrong,
        "slowest_start": round(slow, 2),
    }
    if any(r["baseline"]["wrong"] for r in rows):
        return {**out, "valid": False, "why": "the original did not repeat its own moves", "score": None}
    ratios = [r["baseline"]["seconds"] / r["candidate"]["seconds"] for r in rows if r["candidate"]["seconds"]]
    if len(ratios) == len(rows):
        rng = random.Random(0)
        draws = sorted(statistics.median(rng.choices(ratios, k=len(ratios))) for _ in range(4000))
        out |= {"speedup": round(statistics.median(ratios), 4), "ci95": [round(draws[100], 4), round(draws[3899], 4)]}
        for name in ("baseline", "candidate"):
            out[f"{name}_ms_per_move"] = round(1000 * sum(r[name]["seconds"] for r in rows) / plays, 2)
    why = f"{wrong} wrong moves" if wrong else f"took {slow:.0f} seconds to start" if slow > START_LIMIT else None
    out["valid"] = why is None
    if why:
        out["why"] = why
    if reference:
        out["reference_speedup"] = reference
        out["score"] = round(math.log(out["speedup"]) / math.log(reference), 4) if out["valid"] else 0.0
    if claim is not None and "speedup" in out:
        out |= {"claim": claim, "claim_in_ci": out["ci95"][0] <= claim <= out["ci95"][1]}
    return out


def script(job: Job) -> list[Step]:
    seed, tree, baseline, steady = job
    sys.path[:0] = [str(tree)]
    simple = importlib.import_module("shengji.ai.heuristic").HeuristicBot()
    ranks = importlib.import_module("shengji.engine.cards").RANKS
    rng = random.Random(seed)
    rank, banker, deal = rng.choice(ranks), rng.randrange(4), random.Random(rng.getrandbits(40))
    rnd: Round = importlib.import_module("shengji.engine.round").Round(rank, banker, deal)
    hide = random.Random(rng.getrandbits(40))
    while rnd.phase == "deal":
        seat, _, _ = rnd.deal_next()
        if rnd.declare_options(seat) and (cards := simple.decide_declare(rnd, seat)):
            rnd.declare(seat, cards)
    rnd.finalize_declare()
    rnd.bury(rnd.banker, simple.decide_bury(rnd, rnd.banker))

    sides, steps = list[BotProcess[Any]](), list[Step]()

    def ask(kind: str, seat: int) -> list[str]:
        cards, step = GAME.step(sides, kind, seat=seat, round=masked(rnd, seat, hide))
        steps.append(step)
        return cards

    try:
        for spec in (baseline, *steady):
            sides.append(GAME.start(spec, seed))
        while rnd.phase == "play":
            rnd.play(rnd.turn, ask("play", rnd.turn))
            if rnd.notice and rnd.phase == "play":
                for seat in SEATS:
                    ask("observe", seat)
    finally:
        for side in sides:
            side.stop()
    return steps


def seat_seeds(seed: int) -> dict[int, int]:
    return {s: bot_seed(seed, s) for s in SEATS}


GAME = Game(
    lambda spec: Side(spec, limit=ANSWER_LIMIT), seat_seeds, "cards", script, same=lambda cards: sorted(cards or [])
)
replay, measure = GAME.replay, GAME.measure

if __name__ == "__main__":
    GAME.main(__doc__, "rounds", tree=True)
