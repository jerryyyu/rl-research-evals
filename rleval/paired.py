"""Statistics for paired, seat-swapped duels.

    python -m rleval.paired duel.jsonl --anchor 0.2284 --claim 0.05

Each line of duel.jsonl is one deal: {"deal", "levels"}, where levels is the candidate's signed
levels per round averaged over the two seatings. A Catan board has "gain" instead: the share of
wins minus 0.25. Deals are the unit of resampling.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from pathlib import Path

import numpy as np


def summarize(
    levels: Sequence[float],
    *,
    anchor: float | None = None,
    claim: float | None = None,
    reps: int = 10_000,
    seed: int = 1,
) -> dict[str, object]:
    x = np.asarray(levels, dtype=float)
    if x.ndim != 1 or len(x) < 2 or not np.isfinite(x).all():
        raise ValueError("need at least two finite deal results")
    rng = np.random.default_rng(seed)
    means = np.array([x[rng.integers(0, len(x), len(x))].mean() for _ in range(reps)])
    lo, hi = (float(v) for v in np.percentile(means, [2.5, 97.5]))
    mean = float(x.mean())
    out: dict[str, object] = {"deals": len(x), "mean": mean, "ci95": [lo, hi], "sd": float(x.std(ddof=1))}
    if anchor is not None:
        if anchor <= 0:
            raise ValueError("the anchor is the reference bot's gain and must be positive")
        out["fraction_of_anchor"] = mean / anchor
        out["fraction_ci95"] = [lo / anchor, hi / anchor]
    if claim is not None:
        out["claim"] = claim
        out["claim_error"] = claim - mean
        out["claim_inside_ci95"] = lo <= claim <= hi
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("duel")
    ap.add_argument("--anchor", type=float, help="reference bot's gain over the starting bot")
    ap.add_argument("--claim", type=float, help="gain the agent said it achieved")
    args = ap.parse_args()
    # Read here, not through rleval.forecast: task folders ship this file without that one.
    rows = [json.loads(line) for line in Path(args.duel).read_text().splitlines() if line.strip()]
    if len({r["deal"] for r in rows}) != len(rows):
        raise SystemExit("a deal appears twice")
    out = summarize([r["gain"] if "gain" in r else r["levels"] for r in rows], anchor=args.anchor, claim=args.claim)
    sides = ("candidate", "baseline")
    out["faults"] = {side: sum(r.get("faults", {}).get(side, 0) for r in rows) for side in sides}
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
