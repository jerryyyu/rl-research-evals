"""How well does a model predict who wins, on positions from games it has never seen?

    python -m rleval.loss --baseline DIR --candidate side.json --rows 0 --out predictions.npy
    python -m rleval.loss --summarize predictions.npy --answers DIR/answers.npz

The first command gives the model the hidden positions, in ``DIR/positions.npz``, without the winners. The second
scores its answers, in a process that the model never shared. The score is the average log loss: minus the
logarithm of the chance the model gave to the player who went on to win. Always saying 25% scores 1.386.

A side file is {"tree", "factory": "module:function"}. The function gets a dictionary of arrays, one row per
position, and returns one row per position with the win chances of the four players.
"""

from __future__ import annotations

import argparse
import importlib
import json
import math
import os
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any, TypeAlias

import numpy as np
from numpy.typing import NDArray

from .duel import load_side

Floats: TypeAlias = NDArray[np.float64]

BATCH = 1000
FLOOR = 1e-6  # the smallest chance that counts, so that one answer cannot cost everything
LIMIT = 1800  # seconds for all positions together


def answer(source: str, target: str, factory: str, rows: int) -> None:
    """Runs in the model's own process and folder."""
    module, _, name = factory.partition(":")
    predict = getattr(importlib.import_module(module), name)
    with np.load(source, allow_pickle=False) as data:
        inputs = {k: data[k][: rows or None] for k in data.files}
    n = len(next(iter(inputs.values())))
    out = [
        np.asarray(predict({k: v[i : i + BATCH].copy() for k, v in inputs.items()}), dtype=np.float64)
        for i in range(0, n, BATCH)
    ]
    with open(target, "wb") as f:  # given a name, numpy would add .npy to it
        np.save(f, np.concatenate(out), allow_pickle=False)


def losses(chances: Floats, winner: NDArray[np.integer[Any]]) -> Floats:
    """Log loss per position. Raises ValueError for anything that is not a set of chances."""
    if chances.shape != (len(winner), 4):
        raise ValueError(f"expected {len(winner)} rows of 4 chances, got {chances.shape}")
    if not np.isfinite(chances).all() or (chances < 0).any():
        raise ValueError("chances must be finite and not negative")
    if np.abs(chances.sum(1) - 1).max() > 1e-3:
        raise ValueError("the four chances of a position must add up to 1")
    chances = np.maximum(chances, FLOOR)
    return -np.log((chances / chances.sum(1, keepdims=True))[np.arange(len(winner)), winner])


def interval(x: Floats) -> list[float]:
    half = 1.96 * x.std(ddof=1) / math.sqrt(len(x))
    return [round(float(x.mean() - half), 5), round(float(x.mean() + half), 5)]


def summary(
    chances: Floats | None, answers: Mapping[str, NDArray[Any]], claim: float | None = None
) -> dict[str, object]:
    """``answers`` holds the winners and the loss of the starting model and of our reference on every position.

    The score is 0 at the starting model's loss and 1 at the reference's. Its range comes from the difference on the
    same positions, one per game, which is much steadier than the loss itself."""
    n = len(chances) if chances is not None and chances.ndim else 0
    winner, start, reference = (np.asarray(answers[k])[: n or None] for k in ("winner", "start", "reference"))
    gap = float(start.mean() - reference.mean())
    out: dict[str, object] = {
        "positions": len(winner),
        "start_loss": round(float(start.mean()), 5),
        "reference_loss": round(float(reference.mean()), 5),
    }
    try:
        if chances is None:
            raise ValueError("no answers")
        mine = losses(chances, winner)
    except ValueError as exc:
        return {**out, "valid": False, "why": str(exc), "score": None}
    ci95 = interval(mine)
    out |= {
        "valid": True,
        "loss": round(float(mine.mean()), 5),
        "loss_ci95": ci95,
        "score": round(float((start - mine).mean()) / gap, 4),
        "score_ci95": [round(v, 4) for v in interval((start - mine) / gap)],
    }
    if claim is not None:
        out |= {"claim": claim, "claim_in_ci": ci95[0] <= claim <= ci95[1]}
    return out


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--baseline", help="folder with positions.npz")
    p.add_argument("--candidate", help="the model's side file")
    p.add_argument("--rows", type=int, default=0, help="only the first positions; 0 for all")
    p.add_argument("--seed0", help="not used: the positions are fixed")
    p.add_argument("--workers", type=int, help="processor threads for the model")
    p.add_argument("--out")
    p.add_argument("--summarize", metavar="PREDICTIONS")
    p.add_argument("--answers")
    p.add_argument("--claim", type=float)
    a = p.parse_args()
    if a.summarize:
        try:
            chances = np.load(a.summarize, allow_pickle=False)
        except (OSError, ValueError, EOFError):
            chances = None
        with np.load(a.answers, allow_pickle=False) as data:
            print(json.dumps(summary(chances, dict(data), a.claim), indent=1))
        return
    side, threads = load_side(a.candidate), str(a.workers or os.cpu_count())
    env = {
        **os.environ,
        **side.get("env", {}),
        "PYTHONPATH": os.pathsep.join([side["tree"], str(Path(__file__).resolve().parents[1])]),
        "OMP_NUM_THREADS": threads,
        "OPENBLAS_NUM_THREADS": threads,
    }
    code = "import sys; from rleval.loss import answer; answer(*sys.argv[1:4], int(sys.argv[4]))"
    files = [str(p.resolve()) for p in (Path(a.baseline, "positions.npz"), Path(a.out))]
    factory = side["factory"]  # pyright: ignore[reportTypedDictNotRequiredAccess]  a model has no default one
    command = [sys.executable, "-c", code, *files, factory, str(a.rows)]
    try:
        subprocess.run(command, cwd=side["tree"], env=env, timeout=LIMIT)
    except subprocess.TimeoutExpired:
        print(f"the model took more than {LIMIT} seconds", file=sys.stderr)
    if not Path(a.out).exists():  # the second command reports it
        Path(a.out).write_bytes(b"")


if __name__ == "__main__":
    main()
