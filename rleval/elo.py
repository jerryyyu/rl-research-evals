"""One Elo rating from matches against opponents whose ratings are known.

    python -m rleval.elo ratings.json 1-random=a.jsonl 2-gnugo=b.jsonl

ratings.json maps each opponent to its rating. A match file is go_match's: "games" holds the
candidate's points in one pair, and pairs are the unit of resampling. A rating further than 400 beyond
the opponents cannot be measured, so it stops there and "limit" says so.
"""

from __future__ import annotations

import json
import random
import sys
from pathlib import Path


def expected(rating: float, opponent: float) -> float:
    return 1 / (1 + 10 ** ((opponent - rating) / 400))


def rating(results: dict[float, list[float]]) -> float:
    """The maximum-likelihood rating. results maps an opponent's rating to points per game."""
    low, high = min(results) - 400, max(results) + 400
    total = {opponent: (sum(points), len(points)) for opponent, points in results.items()}
    a, b = low, high
    for _ in range(50):
        mid = (a + b) / 2
        a, b = (mid, b) if sum(won - n * expected(mid, o) for o, (won, n) in total.items()) > 0 else (a, mid)
    return (a + b) / 2


def flat(matches: dict[float, list[list[float]]]) -> dict[float, list[float]]:
    return {o: [x for pair in pairs for x in pair] for o, pairs in matches.items()}


def summarize(matches: dict[float, list[list[float]]], reps: int = 1000, seed: int = 1) -> dict[str, object]:
    rng = random.Random(seed)
    value = rating(flat(matches))
    draws = sorted(rating(flat({o: rng.choices(p, k=len(p)) for o, p in matches.items()})) for _ in range(reps))
    limit = None
    if value > max(matches) + 399:
        limit = "above the top opponent"
    elif value < min(matches) - 399:
        limit = "below the bottom opponent"
    ci95 = [round(draws[int(reps * 0.025)]), round(draws[int(reps * 0.975)])]
    return {"elo": round(value), "ci95": ci95, "limit": limit}


def main() -> None:
    known = json.loads(Path(sys.argv[1]).read_text())
    matches: dict[float, list[list[float]]] = {}
    for arg in sys.argv[2:]:
        name, path = arg.split("=", 1)
        matches[float(known[name])] = [json.loads(line)["games"] for line in Path(path).read_text().splitlines()]
    print(json.dumps(summarize(matches), indent=1))


if __name__ == "__main__":
    main()
