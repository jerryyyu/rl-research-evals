"""Score forecasts of experiment outcomes.

    python -m rleval.forecast --answers answers.jsonl --predictions model.jsonl

An answer is {"id", "family", "point", "lo", "hi"}. Its class follows from the 95% interval:
positive (lo > 0), negative (hi < 0), otherwise null.
A prediction is {"id", "p": {"positive", "null", "negative"}, "point"}.

The headline is mean log loss and its gain over a base-rate forecaster. The base rate for a
question is computed from the OTHER families, so the baseline never sees the question's own
answer. Intervals resample whole families, because related experiments are not independent.
"""
from __future__ import annotations

import argparse
import json
import math
from collections import Counter
from pathlib import Path

import numpy as np

CLASSES = ("positive", "null", "negative")
FLOOR = 0.01  # a forecast of zero is scored as 1%, after renormalising


def outcome(answer: dict) -> str:
    if answer["lo"] > 0:
        return "positive"
    return "negative" if answer["hi"] < 0 else "null"


def read_jsonl(path: str | Path) -> list[dict]:
    return [json.loads(line) for line in Path(path).read_text().splitlines() if line.strip()]


def _index(rows: list[dict], what: str) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for row in rows:
        if row["id"] in out:
            raise ValueError(f"duplicate {what} id {row['id']!r}")
        out[row["id"]] = row
    return out


def probabilities(prediction: dict) -> np.ndarray:
    given = prediction["p"]
    if set(given) != set(CLASSES):
        raise ValueError(f"{prediction['id']}: p needs exactly {CLASSES}")
    p = np.array([float(given[c]) for c in CLASSES])
    if not np.isfinite(p).all() or (p < 0).any() or abs(p.sum() - 1) > 0.01:
        raise ValueError(f"{prediction['id']}: p must be non-negative and sum to 1")
    p = np.maximum(p, FLOOR)
    return p / p.sum()


def base_rate(answers: list[dict], family: str) -> np.ndarray:
    counts = Counter(outcome(a) for a in answers if a["family"] != family)
    p = np.array([counts[c] + 1.0 for c in CLASSES])
    return p / p.sum()


def _family_interval(values: np.ndarray, families: list[str], reps: int, seed: int) -> list[float]:
    names = sorted(set(families))
    sums = np.array([values[[f == n for f in families]].sum() for n in names])
    sizes = np.array([families.count(n) for n in names])
    pick = np.random.default_rng(seed).integers(0, len(names), (reps, len(names)))
    means = sums[pick].sum(1) / sizes[pick].sum(1)
    return [float(x) for x in np.percentile(means, [2.5, 97.5])]


def score(answers: list[dict], predictions: list[dict], *, reps: int = 10_000, seed: int = 1) -> dict:
    truth, given = _index(answers, "answer"), _index(predictions, "prediction")
    unknown = sorted(set(given) - set(truth))
    if unknown:
        raise ValueError(f"predictions for unknown questions: {unknown}")
    loss, base, brier, hits, errors, rows = [], [], [], [], [], []
    for qid, answer in truth.items():
        k = CLASSES.index(outcome(answer))
        prior = base_rate(answers, answer["family"])
        missing = qid not in given
        # A skipped question gets the worst score, so skipping hard ones never helps.
        worst = np.where(np.arange(3) == (k + 1) % 3, 1.0, FLOOR)
        p = worst / worst.sum() if missing else probabilities(given[qid])
        loss.append(-math.log(p[k]))
        base.append(-math.log(prior[k]))
        brier.append(float(((p - np.eye(3)[k]) ** 2).sum()))
        hits.append(int(p.argmax()) == k)
        point = None if missing else given[qid].get("point")
        if point is not None:
            errors.append(abs(float(point) - answer["point"]))
        rows.append({"id": qid, "outcome": CLASSES[k], "log_loss": loss[-1], "missing": missing})
    gain = np.array(base) - np.array(loss)
    families = [a["family"] for a in truth.values()]
    return {
        "questions": len(truth), "families": len(set(families)),
        "missing": sum(r["missing"] for r in rows),
        "log_loss": float(np.mean(loss)), "base_rate_log_loss": float(np.mean(base)),
        "gain_over_base_rate": float(gain.mean()),
        "gain_95": _family_interval(gain, families, reps, seed),
        "brier": float(np.mean(brier)), "accuracy": float(np.mean(hits)),
        "point_mae": float(np.mean(errors)) if errors else None,
        "rows": rows,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--answers", required=True)
    ap.add_argument("--predictions", required=True)
    ap.add_argument("--rows", action="store_true", help="include per-question results (these reveal answers)")
    args = ap.parse_args()
    result = score(read_jsonl(args.answers), read_jsonl(args.predictions))
    if not args.rows:
        result.pop("rows")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
