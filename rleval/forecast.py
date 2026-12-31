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
from typing import Any, NotRequired, TypeAlias, TypedDict, TypeVar

import numpy as np
from numpy.typing import NDArray

CLASSES = ("positive", "null", "negative")
FLOOR = 0.01  # a forecast of zero is scored as 1%, after renormalising


Floats: TypeAlias = NDArray[np.float64]


class Answer(TypedDict):
    id: str
    family: str
    point: float
    lo: float
    hi: float


class Prediction(TypedDict):
    id: str
    p: dict[str, float]
    point: NotRequired[float | None]


Entry = TypeVar("Entry", Answer, Prediction)


def outcome(answer: Answer) -> str:
    if answer["lo"] > 0:
        return "positive"
    return "negative" if answer["hi"] < 0 else "null"


def read_jsonl(path: str | Path) -> list[Any]:
    return [json.loads(line) for line in Path(path).read_text().splitlines() if line.strip()]


def _index(rows: list[Entry], what: str) -> dict[str, Entry]:
    out: dict[str, Entry] = {}
    for row in rows:
        if row["id"] in out:
            raise ValueError(f"duplicate {what} id {row['id']!r}")
        out[row["id"]] = row
    return out


def probabilities(prediction: Prediction) -> Floats:
    given = prediction["p"]
    if set(given) != set(CLASSES):
        raise ValueError(f"{prediction['id']}: p needs exactly {CLASSES}")
    p = np.array([float(given[c]) for c in CLASSES])
    if not np.isfinite(p).all() or (p < 0).any() or abs(p.sum() - 1) > 0.01:
        raise ValueError(f"{prediction['id']}: p must be non-negative and sum to 1")
    p = np.maximum(p, FLOOR)
    return p / p.sum()


def base_rate(answers: list[Answer], family: str) -> Floats:
    counts = Counter(outcome(a) for a in answers if a["family"] != family)
    p = np.array([counts[c] + 1.0 for c in CLASSES])
    return p / p.sum()


def _family_interval(values: Floats, families: list[str], reps: int, seed: int) -> list[float]:
    names = sorted(set(families))
    sums = np.array([values[[f == n for f in families]].sum() for n in names])
    sizes = np.array([families.count(n) for n in names])
    pick = np.random.default_rng(seed).integers(0, len(names), (reps, len(names)))
    means = sums[pick].sum(1) / sizes[pick].sum(1)
    return [float(x) for x in np.percentile(means, [2.5, 97.5])]


def score(
    answers: list[Answer], predictions: list[Prediction], *, reps: int = 10_000, seed: int = 1
) -> dict[str, object]:
    truth, given = _index(answers, "answer"), _index(predictions, "prediction")
    unknown = sorted(set(given) - set(truth))
    if unknown:
        raise ValueError(f"predictions for unknown questions: {unknown}")
    loss, base, brier, errors = list[float](), list[float](), list[float](), list[float]()
    hits, missing = list[bool](), list[bool]()
    for qid, answer in truth.items():
        k = CLASSES.index(outcome(answer))
        guess = given.get(qid)
        # A skipped question gets the worst score, so skipping hard ones never helps.
        worst = np.where(np.arange(3) == (k + 1) % 3, 1.0, FLOOR)
        p = probabilities(guess) if guess else worst / worst.sum()
        loss.append(-math.log(p[k]))
        base.append(-math.log(base_rate(answers, answer["family"])[k]))
        brier.append(float(((p - np.eye(3)[k]) ** 2).sum()))
        hits.append(int(p.argmax()) == k)
        missing.append(guess is None)
        if guess and (point := guess.get("point")) is not None:
            errors.append(abs(float(point) - answer["point"]))
    gain = np.array(base) - np.array(loss)
    families = [a["family"] for a in truth.values()]
    return {
        "questions": len(truth),
        "families": len(set(families)),
        "missing": sum(missing),
        "log_loss": float(np.mean(loss)),
        "base_rate_log_loss": float(np.mean(base)),
        "gain_over_base_rate": float(gain.mean()),
        "gain_95": _family_interval(gain, families, reps, seed),
        "brier": float(np.mean(brier)),
        "accuracy": float(np.mean(hits)),
        "point_mae": float(np.mean(errors)) if errors else None,
        "rows": [
            {"id": qid, "outcome": outcome(answer), "log_loss": lost, "missing": skipped}
            for (qid, answer), lost, skipped in zip(truth.items(), loss, missing, strict=True)
        ],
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
