import math
from pathlib import Path

import pytest

from rleval.forecast import CLASSES, FLOOR, base_rate, outcome, read_jsonl, score

EXAMPLES = Path(__file__).parents[1] / "examples" / "forecast"
ANSWERS = [
    {"id": "a", "family": "f1", "point": .03, "lo": .01, "hi": .05},
    {"id": "b", "family": "f1", "point": .02, "lo": .001, "hi": .04},
    {"id": "c", "family": "f2", "point": 0., "lo": -.02, "hi": .02},
    {"id": "d", "family": "f3", "point": -.03, "lo": -.05, "hi": -.01},
]


def sure(qid, cls):
    return {"id": qid, "p": {c: float(c == cls) for c in CLASSES}, "point": 0.0}


def test_outcome_needs_the_interval_to_exclude_zero():
    assert [outcome(a) for a in ANSWERS] == ["positive", "positive", "null", "negative"]
    assert outcome({"lo": 0.0, "hi": 0.1}) == "null"


def test_perfect_beats_base_rate_and_wrong_loses():
    right = score(ANSWERS, [sure(a["id"], outcome(a)) for a in ANSWERS])
    assert right["accuracy"] == 1 and right["gain_over_base_rate"] > 0
    assert right["log_loss"] == pytest.approx(-math.log(1 / (1 + 2 * FLOOR)))
    wrong = score(ANSWERS, [sure(a["id"], "negative" if outcome(a) != "negative" else "positive") for a in ANSWERS])
    assert wrong["gain_over_base_rate"] < 0


def test_base_rate_never_sees_its_own_family():
    changed = [dict(a, lo=-.1, hi=-.05) if a["family"] == "f1" else a for a in ANSWERS]
    assert (base_rate(ANSWERS, "f1") == base_rate(changed, "f1")).all()


def test_skipping_a_question_never_helps():
    some = [sure(a["id"], "negative") for a in ANSWERS]
    skipped = score(ANSWERS, some[1:])
    assert skipped["missing"] == 1 and skipped["log_loss"] >= score(ANSWERS, some)["log_loss"]


@pytest.mark.parametrize("p", [{"positive": 1.0}, {"positive": .9, "null": .9, "negative": 0},
                               {"positive": 1.2, "null": -.2, "negative": 0},
                               {"positive": math.nan, "null": .5, "negative": .5}])
def test_bad_probabilities_are_refused(p):
    with pytest.raises(ValueError):
        score(ANSWERS, [{"id": "a", "p": p}])


def test_unknown_and_duplicate_ids_are_refused():
    with pytest.raises(ValueError):
        score(ANSWERS, [sure("zzz", "null")])
    with pytest.raises(ValueError):
        score(ANSWERS, [sure("a", "null")] * 2)


def test_example_files_score():
    out = score(read_jsonl(EXAMPLES / "answers.jsonl"), read_jsonl(EXAMPLES / "predictions.jsonl"))
    assert out["questions"] == 3 and out["missing"] == 0
