"""How much faster is a sped-up chess bot, and does it still play the same moves?

    python -m rleval.chess2_speed --baseline BASE/side.json --candidate side.json \\
        --seed0 N --games 10 --workers 4 --out speed.jsonl
    python -m rleval.chess2_speed --summarize speed.jsonl

The original plays whole games against itself, by the rules of chess2_match, one process playing both colours. Both versions are then
asked for every one of those moves, one game at a time, taking turns on one processor core. After each answer the game
continues with the original's move, so one difference does not lead to others.

Moves: every answer must be the original's. The bot searches a fixed number of positions and has no clock, so it repeats itself.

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
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import chess

from .chess2_match import BANK, STEP, ClockSide, opening, result
from .duel import bot_seed, load_side
from .speed import ANSWER_LIMIT, LIBC, START_LIMIT, busy, clear, summary

CLOCK = (BANK, BANK, STEP)  # always full: the bots do not use it


def script(job) -> list[dict]:
    """One game played by the original: every request and its answer."""
    seed, baseline = job
    board, moves, side, steps = chess.Board(), opening(seed), ClockSide(baseline), []
    for move in moves:
        board.push_uci(move)
    side.limits["choose"] = ANSWER_LIMIT
    try:
        side.ask("new", seeds=bot_seed(seed, 0))
        while result(board) is None:
            ok, move = side.ask("choose", moves=moves, clock=CLOCK)
            if not ok or chess.Move.from_uci(move) not in board.legal_moves:
                raise RuntimeError(f"the original failed: {move} {side.errors}")
            steps.append({"body": pickle.dumps({"kind": "choose", "moves": moves, "clock": CLOCK}), "move": move})
            board.push_uci(move)
            moves = [*moves, move]
    finally:
        side.stop()
    return steps


def replay(spec: dict, seed: int, steps: list[dict], core: int, rest: set[int], shared: bool) -> dict:
    """Ask one bot for every move of a game. A lost bot has no answers from then on."""
    side = ClockSide(spec)
    side.limits["new"] = 2 * START_LIMIT
    os.sched_setaffinity(0, {core})  # the bot inherits this
    started = time.monotonic()
    try:
        ready = side.ask("new", seeds=bot_seed(seed, 0))[0]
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
            answers.append(answer.get("move") if answer.get("ok") else None)
        wall, used = time.monotonic() - wall, busy() - used
    side.stop()
    clear()
    answers += [None] * (len(steps) - len(answers))
    wrong = [i for i, (s, a) in enumerate(zip(steps, answers)) if a != s["move"]]
    return {"seconds": wall if shared else max(wall, used), "wall": wall, "processor": used, "loading": loading,
            "same": len(steps) - len(wrong), "wrong": wrong}


def measure(seeds, baseline, candidate, workers, shared=False, show=lambda row: None) -> list[dict]:
    LIBC.prctl(36, 1, 0, 0, 0)  # programs that a bot leaves behind come back to us
    LIBC.prctl(4, 0, 0, 0, 0)   # a bot cannot read our memory, which holds the answers
    cores = sorted(os.sched_getaffinity(0))
    core, rest = cores[-1], set(cores[:-1]) or set(cores)
    with ProcessPoolExecutor(workers) as pool:
        scripts = list(pool.map(script, [(s, baseline) for s in seeds]))
    rows = []
    for i, (seed, steps) in enumerate(zip(seeds, scripts)):
        pair = [("baseline", baseline), ("candidate", candidate)]
        got = {name: replay(spec, seed, steps, core, rest, shared) for name, spec in (pair if i % 2 else pair[::-1])}
        rows.append({"round": i, "plays": len(steps), "counted": len(steps), **got})
        show(rows[-1])
    return rows


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--baseline", help="the original's side file")
    p.add_argument("--candidate")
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
        measure(seeds, load_side(a.baseline), load_side(a.candidate), a.workers, a.shared, show)


if __name__ == "__main__":
    main()
