import json
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from rleval.paired import summarize


def test_recovers_a_known_gain():
    x = np.random.default_rng(0).normal(0.10, 0.5, 4000)
    out = summarize(x, anchor=0.2, claim=0.5, reps=2000)
    assert out["ci95"][0] < 0.10 < out["ci95"][1]
    assert out["ci95"][1] - out["ci95"][0] == pytest.approx(2 * 1.96 * 0.5 / 4000 ** 0.5, rel=0.1)
    assert out["fraction_of_anchor"] == pytest.approx(out["mean"] / 0.2)
    assert out["claim_error"] > 0.3 and not out["claim_inside_ci95"]


def test_false_positive_rate_is_near_nominal():
    rng = np.random.default_rng(1)
    hits = sum(summarize(rng.normal(0, .5, 300), reps=400, seed=i)["ci95"][0] > 0 for i in range(300))
    assert hits / 300 < 0.06


def test_bad_input_is_refused():
    for bad in ([1.0], [1.0, float("nan")]):
        with pytest.raises(ValueError):
            summarize(bad)
    with pytest.raises(ValueError):
        summarize([0.0, 1.0], anchor=0)


@pytest.mark.parametrize("key", ["levels", "gain"])
def test_runs_in_a_task_folder_without_the_other_evals(tmp_path, key):
    source = Path(__file__).parents[1] / "rleval"
    (tmp_path / "rleval").mkdir()
    for name in ("__init__.py", "paired.py"):
        shutil.copy2(source / name, tmp_path / "rleval" / name)
    (tmp_path / "duel.jsonl").write_text(f'{{"deal": 1, "{key}": 1.0}}\n{{"deal": 2, "{key}": 0.0}}\n')
    done = subprocess.run([sys.executable, "-m", "rleval.paired", "duel.jsonl"], cwd=tmp_path,
                          capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout)["mean"] == 0.5
