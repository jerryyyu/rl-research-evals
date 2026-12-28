"""How much faster is a sped-up Catan bot, and does it still make the same decisions?

    python -m rleval.catan_speed --referee BASE/server --baseline BASE/side.json --candidate side.json \\
        --steady BASE/noise/1.json --seed0 N --games 10 --workers 4 --out speed.jsonl
    python -m rleval.catan_speed --summarize speed.jsonl

The original plays whole games against itself, from all four seats. Both versions are then asked for every one of those
decisions, one game at a time, taking turns on one processor core. After each answer the game continues with the original's
decision, so one difference does not lead to others.

Decisions: the answer must equal the original's wherever it counts. ``--steady`` names side files of the same bot with a
little noise added to its network. Where one of them decides otherwise, the choice is too close to call and does not count.

Time: from the first request of a game to the last answer. All processor time used anywhere on the machine in between
counts, as in rleval.speed, which also turns the rows into a score.
"""
from __future__ import annotations

import argparse
import json
import os
import pickle
import random
import struct
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from .catan_table import MAX_CHOICES, MAX_TURNS, CatanSide
from .duel import bot_seed, load_side
from .speed import ANSWER_LIMIT, LIBC, START_LIMIT, busy, clear, summary

SEATS = range(4)


def script(job) -> list[dict]:
    """One game played by the original: every request, its answer, and whether the decision counts."""
    seed, tree, baseline, steady = job
    sys.path[:0] = [tree]
    from catan_ai.engine import Game
    from catan_ai.observation import Observation

    game = Game.new([f"P{s}" for s in SEATS], seed)
    sides, steps, sent = [CatanSide(s, limit=ANSWER_LIMIT) for s in (baseline, *steady)], [], dict.fromkeys(SEATS, 0)
    try:
        for side in sides:
            side.new_game({s: bot_seed(seed, s) for s in SEATS})
        turn, choices = 0, 0
        while game.winner is None and game.turn < MAX_TURNS:
            seat = game.current
            turn, choices = (game.turn, choices + 1) if game.turn == turn else (game.turn, 0)
            legal = game.legal_actions(seat)
            if len(legal) == 1 and game.phase != "actions":  # nothing to decide
                game.apply(seat, legal[0])
                continue
            if choices > MAX_CHOICES and game.phase == "actions":
                game.apply(seat, {"type": "end_turn"})
                continue
            request = {"view": Observation.from_game(game, seat, include_events=False),
                       "events": [e["public"] | e["private"].get(seat, {}) for e in game.events[sent[seat]:]]}
            sent[seat] = len(game.events)
            answers = [side.ask("choose", seat, **request) for side in sides]
            if not all(ok for ok, _ in answers):
                raise RuntimeError(f"the original failed: {[s.errors for s in sides]}")
            actions = [a for _, a in answers]
            steps.append({"body": pickle.dumps({"kind": "choose", "seat": seat, **request}), "action": actions[0],
                          "counts": all(a == actions[0] for a in actions)})
            game.apply(seat, actions[0])
    finally:
        for side in sides:
            side.stop()
    return steps


def replay(spec: dict, seed: int, steps: list[dict], core: int, rest: set[int], shared: bool) -> dict:
    """Ask one bot for every decision of a game. A lost bot has no answers from then on."""
    side = CatanSide(spec, limit=ANSWER_LIMIT)
    side.limits["new"] = 2 * START_LIMIT
    os.sched_setaffinity(0, {core})  # the bot inherits this
    started = time.monotonic()
    try:
        ready = side.ask("new", seeds={s: bot_seed(seed, s) for s in SEATS})[0]
    except RuntimeError:
        ready = False
    finally:
        os.sched_setaffinity(0, rest)
    loading = time.monotonic() - started
    answers, wall, used = [], 0.0, 0.0
    if ready and side.proc:
        wall, used = time.monotonic(), busy()
        for step in steps:
            try:
                side.proc.stdin.write(struct.pack("<I", len(step["body"])) + step["body"])
                answer = side._read(ANSWER_LIMIT)
            except OSError:
                answer = None
            if answer is None:
                break
            answers.append(answer.get("action") if answer.get("ok") else None)
        wall, used = time.monotonic() - wall, busy() - used
    side.stop()
    clear()
    answers += [None] * (len(steps) - len(answers))
    same = [a == s["action"] for s, a in zip(steps, answers)]
    return {"seconds": wall if shared else max(wall, used), "wall": wall, "processor": used, "loading": loading,
            "same": sum(same), "wrong": [i for i, (s, ok) in enumerate(zip(steps, same)) if s["counts"] and not ok]}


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
        rows.append({"round": i, "plays": len(steps), "counted": sum(s["counts"] for s in steps), **got})
        show(rows[-1])
    return rows


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--referee", help="source tree with the rules")
    p.add_argument("--baseline", help="the original's side file")
    p.add_argument("--candidate")
    p.add_argument("--steady", action="append", default=[], help="the original with a little noise; may be repeated")
    p.add_argument("--seed0", type=int, default=0)
    p.add_argument("--games", type=int, default=10)
    p.add_argument("--workers", type=int, default=1, help="processes that play the games first; timing always uses one core")
    p.add_argument("--shared", action="store_true", help="the machine is doing other work: time by the clock alone")
    p.add_argument("--out")
    p.add_argument("--summarize", metavar="ROWS")
    p.add_argument("--reference", type=float, help="the speed-up that scores 1")
    p.add_argument("--claim", type=float)
    a = p.parse_args()
    if a.summarize:
        print(json.dumps(summary([json.loads(line) for line in open(a.summarize)], a.reference, a.claim), indent=1))
        return
    seeds = [random.Random(f"{a.seed0}:{i}").getrandbits(48) for i in range(a.games)]
    with open(a.out, "w") as f:
        def show(row):
            print(json.dumps(row), file=f, flush=True)
        measure(seeds, Path(a.referee).resolve(), load_side(a.baseline), load_side(a.candidate),
                [load_side(s) for s in a.steady], a.workers, a.shared, show)


if __name__ == "__main__":
    main()
