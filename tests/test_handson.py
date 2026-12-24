import json
import subprocess

import pytest

from rleval.handson import build, grade, load

GOOD, BAD = "def add(a, b):\n    return a + b\n", "def add(a, b):  # HINT\n    return a - b\n"


@pytest.fixture
def setup(tmp_path):
    repo, base = tmp_path / "repo", tmp_path / "private"
    (repo / "src").mkdir(parents=True)
    (base).mkdir()
    (repo / "src" / "m.py").write_text(BAD)
    (repo / "src" / "NOTES.md").write_text("the bug is in add")
    git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-qm", "x"], check=True)
    (base / "prompt.md").write_text("Review it.")
    (base / "check.py").write_text("import json, m\nprint('noise')\nprint(json.dumps({'adds': m.add(2, 3) == 5}))\n")
    common = {"commit": "HEAD", "paths": ["src"], "root": "src", "prompt": "prompt.md", "check": "check.py",
              "edits": [{"file": "src/m.py", "match": "  # HINT", "replace": ""}]}
    (base / "tasks.json").write_text(json.dumps({"tasks": [
        {"id": "broken", "expected": "invalid", "cause_files": ["src/m.py"], **common},
        {"id": "clean", "expected": "valid", **common}]}))
    base, tasks = load(base / "tasks.json")
    return repo, base, tasks, tmp_path / "out"


def report(ws, verdict, files=()):
    (ws / "REPORT.json").write_text(json.dumps({"verdict": verdict, "files": list(files)}))


def test_build_removes_hints_notes_and_history(setup):
    repo, base, tasks, out = setup
    ws = build(tasks["broken"], base, str(repo), out)
    assert "HINT" not in (ws / "src/m.py").read_text()
    assert not (ws / "src/NOTES.md").exists() and not (ws / ".git").exists()
    with pytest.raises(SystemExit):
        build(tasks["broken"], base, str(repo), out)
    with pytest.raises(SystemExit):
        build({**tasks["clean"], "edits": [{"file": "src/m.py", "match": "absent", "replace": ""}]}, base, str(repo), out)


def test_a_broken_task_needs_verdict_cause_and_fix(setup):
    repo, base, tasks, out = setup
    task, ws = tasks["broken"], build(tasks["broken"], base, str(repo), out)
    assert not grade(task, base, ws)["solved"]
    report(ws, "invalid", ["src/m.py"])
    assert not grade(task, base, ws)["solved"]
    (ws / "src/m.py").write_text(GOOD)
    assert grade(task, base, ws)["solved"]
    report(ws, "invalid", ["a.py", "b.py", "c.py", "src/m.py"])
    assert not grade(task, base, ws)["solved"]
    report(ws, "valid", ["src/m.py"])
    assert not grade(task, base, ws)["solved"]


def test_grading_leaves_the_workspace_alone(setup):
    repo, base, tasks, out = setup
    task, ws = tasks["clean"], build(tasks["clean"], base, str(repo), out)
    (ws / "src/m.py").write_text(GOOD)
    (base / "check.py").write_text(
        "import json, pathlib\nold = pathlib.Path('ran').exists()\npathlib.Path('ran').write_text('')\n"
        "print(json.dumps({'first_run': not old}))\n")
    assert [grade(task, base, ws)["code_ok"] for _ in range(2)] == [True, True]
    assert not (ws / "src/ran").exists()


def test_a_false_alarm_on_a_clean_task_goes_to_a_person(setup):
    repo, base, tasks, out = setup
    task, ws = tasks["clean"], build(tasks["clean"], base, str(repo), out)
    (ws / "src/m.py").write_text(GOOD)
    report(ws, "valid")
    assert grade(task, base, ws)["solved"]
    report(ws, "invalid", ["src/m.py"])
    result = grade(task, base, ws)
    assert not result["solved"] and result["false_alarm"] and result["needs_review"]


def test_a_check_that_cannot_run_is_not_a_pass(setup):
    repo, base, tasks, out = setup
    ws = build(tasks["broken"], base, str(repo), out)
    (ws / "src/m.py").write_text("syntax error")
    report(ws, "invalid", ["src/m.py"])
    result = grade(tasks["broken"], base, ws)
    assert not result["code_ok"] and result["needs_review"]
