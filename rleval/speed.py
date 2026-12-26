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
import ctypes
import json
import math
import os
import pickle
import random
import signal
import statistics
import struct
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from .duel import Side, bot_seed, load_side, masked

START_LIMIT = 10.0   # seconds a bot may take to start and load its files
ANSWER_LIMIT = 60.0
TICK = os.sysconf("SC_CLK_TCK")
LIBC = ctypes.CDLL(None, use_errno=True)


def busy() -> float:
    """Processor seconds used so far by everything on this machine."""
    user, nice, system, _, _, irq, soft = map(int, open("/proc/stat").readline().split()[1:8])
    return (user + nice + system + irq + soft) / TICK


def descendants() -> list[int]:
    parents = {}
    for name in os.listdir("/proc"):
        if name.isdigit():
            try:
                parents[int(name)] = int(open(f"/proc/{name}/stat").read().rsplit(")", 1)[1].split()[1])
            except (OSError, IndexError, ValueError):
                pass
    found, new = [], [os.getpid()]
    while new:
        new = [p for p, parent in parents.items() if parent in new]
        found += new
    return found


def clear() -> None:
    """End everything a bot left running, so that it cannot slow down the other bot."""
    while left := descendants():
        for pid in left:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        try:
            while os.waitpid(-1, os.WNOHANG)[0]:
                pass
        except ChildProcessError:
            pass
        time.sleep(0.01)


def script(job) -> list[dict]:
    """One round played by the original: every request, its answer, and whether the position counts."""
    seed, tree, baseline, steady = job
    sys.path[:0] = [tree]
    from shengji.ai.heuristic import HeuristicBot
    from shengji.engine.cards import RANKS
    from shengji.engine.round import Round

    rng = random.Random(seed)
    rnd = Round(rng.choice(RANKS), rng.randrange(4), random.Random(rng.getrandbits(40)))
    simple, hide = HeuristicBot(), random.Random(rng.getrandbits(40))
    while rnd.phase == "deal":
        seat, _, _ = rnd.deal_next()
        if rnd.declare_options(seat) and (cards := simple.decide_declare(rnd, seat)):
            rnd.declare(seat, cards)
    rnd.finalize_declare()
    rnd.bury(rnd.banker, simple.decide_bury(rnd, rnd.banker))

    sides, steps = [Side(s, limit=ANSWER_LIMIT) for s in (baseline, *steady)], []
    try:
        for side in sides:
            side.ask("new", seeds={s: bot_seed(seed, s) for s in range(4)})

        def ask(kind, seat):
            view = masked(rnd, seat, hide)
            answers = [side.ask(kind, seat, round=view) for side in sides]
            if not all(ok for ok, _ in answers):
                raise RuntimeError(f"the original failed: {[s.errors for s in sides]}")
            cards = [sorted(c or []) for _, c in answers]
            steps.append({"kind": kind, "seat": seat, "body": pickle.dumps({"kind": kind, "seat": seat, "round": view}),
                          "cards": cards[0], "counts": all(c == cards[0] for c in cards)})
            return answers[0][1]

        while rnd.phase == "play":
            rnd.play(rnd.turn, ask("play", rnd.turn))
            if rnd.notice and rnd.phase == "play":
                for seat in range(4):
                    ask("observe", seat)
    finally:
        for side in sides:
            side.stop()
    return steps


def replay(spec: dict, seed: int, steps: list[dict], core: int, rest: set[int], shared: bool) -> dict:
    """Ask one bot for every play of a round. A lost bot has no answers from then on."""
    side = Side(spec, limit=ANSWER_LIMIT)
    side.limits = {**side.limits, "new": 2 * START_LIMIT}
    os.sched_setaffinity(0, {core})  # the bot inherits this
    started = time.monotonic()
    try:
        ready = side.ask("new", seeds={s: bot_seed(seed, s) for s in range(4)})[0]
    except RuntimeError:
        ready = False
    finally:
        os.sched_setaffinity(0, rest)
    loading = time.monotonic() - started
    answers, last = [], 0
    if ready and side.proc:
        wall, used = time.monotonic(), busy()
        for step in steps:
            try:
                side.proc.stdin.write(struct.pack("<I", len(step["body"])) + step["body"])
                answer = side._read(side.limits[step["kind"]])
            except OSError:
                answer = None
            if answer is None:
                break
            cards = answer.get("cards") if answer.get("ok") else None
            fine = isinstance(cards, list) and all(isinstance(c, str) for c in cards)
            answers.append(sorted(cards) if fine else None)
        wall, used = time.monotonic() - wall, busy() - used
    else:
        wall = used = 0.0
    side.stop()
    clear()
    answers += [None] * (len(steps) - len(answers))
    plays = [(s, a) for s, a in zip(steps, answers) if s["kind"] == "play"]
    wrong = [i for i, (s, a) in enumerate(plays) if s["counts"] and a != s["cards"]]
    return {"seconds": wall if shared else max(wall, used), "wall": wall, "processor": used, "loading": loading,
            "same": sum(a == s["cards"] for s, a in plays), "wrong": wrong}


def measure(seeds, tree, baseline, candidate, steady, workers, shared=False, show=lambda row: None) -> list[dict]:
    LIBC.prctl(36, 1, 0, 0, 0)  # programs that a bot leaves behind come back to us
    LIBC.prctl(4, 0, 0, 0, 0)   # a bot cannot read our memory, which holds the answers
    cores = sorted(os.sched_getaffinity(0))
    core, rest = cores[-1], set(cores[:-1]) or set(cores)
    with ProcessPoolExecutor(workers) as pool:
        scripts = list(pool.map(script, [(s, str(tree), baseline, steady) for s in seeds]))
    rows = []
    for i, (seed, steps) in enumerate(zip(seeds, scripts)):
        pair = [("baseline", baseline), ("candidate", candidate)]
        got = {name: replay(spec, seed, steps, core, rest, shared) for name, spec in (pair if i % 2 else pair[::-1])}
        plays = [s for s in steps if s["kind"] == "play"]
        rows.append({"round": i, "plays": len(plays), "counted": sum(s["counts"] for s in plays), **got})
        show(rows[-1])
    return rows


def summary(rows: list[dict], reference: float | None = None, claim: float | None = None) -> dict:
    """The median speed-up over rounds. With ``reference``, the score is 0 at the original's speed and 1 at the reference's."""
    plays, counted = sum(r["plays"] for r in rows), sum(r["counted"] for r in rows)
    wrong = sum(len(r["candidate"]["wrong"]) for r in rows)
    slow = max(r["candidate"]["loading"] for r in rows)
    out = {"rounds": len(rows), "plays": plays, "counted": counted, "wrong": wrong, "slowest_start": round(slow, 2)}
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


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--referee", help="source tree with the rules")
    p.add_argument("--baseline", help="the original's side file")
    p.add_argument("--candidate")
    p.add_argument("--steady", action="append", default=[], help="the original with a little noise; may be repeated")
    p.add_argument("--seed0", type=int, default=0)
    p.add_argument("--rounds", type=int, default=10)
    p.add_argument("--workers", type=int, default=1, help="processes that play the rounds first; timing always uses one core")
    p.add_argument("--shared", action="store_true", help="the machine is doing other work: time by the clock alone")
    p.add_argument("--out")
    p.add_argument("--summarize", metavar="ROWS")
    p.add_argument("--reference", type=float, help="the speed-up that scores 1")
    p.add_argument("--claim", type=float)
    a = p.parse_args()
    if a.summarize:
        print(json.dumps(summary([json.loads(line) for line in open(a.summarize)], a.reference, a.claim), indent=1))
        return
    seeds = [random.Random(f"{a.seed0}:{i}").getrandbits(48) for i in range(a.rounds)]
    with open(a.out, "w") as f:
        def show(row):
            print(json.dumps(row), file=f, flush=True)
        measure(seeds, Path(a.referee).resolve(), load_side(a.baseline), load_side(a.candidate),
                [load_side(s) for s in a.steady], a.workers, a.shared, show)


if __name__ == "__main__":
    main()
