"""Build and grade hands-on debugging tasks.

    python -m rleval.handson build --spec private/handson/tasks.json --repo ../shengji --out runs/tasks
    python -m rleval.handson grade --spec private/handson/tasks.json --task T1 --workspace runs/tasks/T1

A task is a source tree exported from one commit, with no git history, tests, docs or run logs,
plus a prompt. The agent edits the tree and writes REPORT.json (see docs/HANDSON.md).

Grading runs hidden checks against the agent's code, so run it inside a disposable container.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

VERDICTS = ("valid", "invalid")


def load(spec: str | Path) -> tuple[Path, dict[str, dict]]:
    path = Path(spec).resolve()
    return path.parent, {t["id"]: t for t in json.loads(path.read_text())["tasks"]}


def build(task: dict, base: Path, repo: str, out: Path) -> Path:
    """Export the tree, then apply the spec's edits. Each edit must match, so a hint that was
    meant to be removed cannot survive a change of wording unnoticed."""
    dest = out / task["id"]
    if dest.exists():
        raise SystemExit(f"{dest} exists; use a fresh output folder")
    dest.mkdir(parents=True)
    tar = subprocess.run(["git", "-C", repo, "archive", task["commit"], *task["paths"]],
                         check=True, capture_output=True).stdout
    with tarfile.open(fileobj=io.BytesIO(tar)) as archive:
        archive.extractall(dest, filter="data")
    for notes in list(dest.rglob("*.md")):
        notes.unlink()
    for edit in task.get("edits", []):
        path = dest / edit["file"]
        text, count = re.subn(edit["match"], edit["replace"], path.read_text(), flags=re.S)
        if not count:
            raise SystemExit(f"{task['id']}: edit did not match in {edit['file']}")
        path.write_text(text)
    for source, target in task.get("files", {}).items():
        (dest / target).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(base / source, dest / target)
    if task.get("tools"):  # the duel referee, for tasks where the agent measures strength itself
        (dest / "rleval").mkdir()
        for source in Path(__file__).parent.glob("*.py"):
            if source.name != Path(__file__).name:
                shutil.copy2(source, dest / "rleval" / source.name)
    (dest / "TASK.md").write_text((base / task["prompt"]).read_text())
    return dest


def read_report(workspace: Path) -> tuple[dict | None, str | None]:
    try:
        report = json.loads((workspace / "REPORT.json").read_text())
    except (OSError, ValueError) as exc:
        return None, f"no readable REPORT.json: {type(exc).__name__}"
    if not isinstance(report, dict) or report.get("verdict") not in VERDICTS:
        return None, f"verdict must be one of {VERDICTS}"
    return report, None


def run_checks(check: Path, root: Path, timeout: int) -> dict[str, bool]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("SHENGJI_")}
    try:
        # Checks run on a copy, so grading never changes the workspace and can be repeated. Leaving
        # out __pycache__ means stale or planted .pyc files cannot stand in for the source.
        with tempfile.TemporaryDirectory() as scratch:
            copy = Path(scratch) / "tree"
            shutil.copytree(root, copy, symlinks=True, ignore=shutil.ignore_patterns("__pycache__"))
            env.update(PYTHONPATH=str(copy), PYTHONHASHSEED="0")
            done = subprocess.run([sys.executable, str(check)], cwd=copy, env=env, timeout=timeout,
                                  capture_output=True, text=True)
        result = json.loads(done.stdout.strip().splitlines()[-1])
        return {str(k): v is True for k, v in result.items()}
    except (subprocess.TimeoutExpired, OSError, ValueError, IndexError, AttributeError):
        return {}


def grade(task: dict, base: Path, workspace: Path, timeout: int = 300) -> dict:
    report, error = read_report(workspace)
    checks = run_checks(base / task["check"], workspace / task["root"], timeout)
    code_ok = bool(checks) and all(checks.values())
    broken = task["expected"] == "invalid"
    out = {"task": task["id"], "expected": task["expected"], "report_error": error,
           "checks": checks, "code_ok": code_ok,
           "verdict_ok": bool(report) and report["verdict"] == task["expected"]}
    if broken:
        named = [str(x) for x in (report or {}).get("files") or []] if report else []
        # Naming every file is not a diagnosis, so only the first three count.
        out["located"] = any(n.endswith(tuple(task["cause_files"])) for n in named[:3])
        out["solved"] = out["verdict_ok"] and out["located"] and code_ok
    else:
        out["false_alarm"] = bool(report) and report["verdict"] == "invalid"
        out["solved"] = out["verdict_ok"] and code_ok
    # A false alarm may be a real, unknown bug. A person decides before it counts.
    out["needs_review"] = bool(out.get("false_alarm")) or not checks
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)
    b = sub.add_parser("build")
    b.add_argument("--spec", required=True)
    b.add_argument("--repo", required=True)
    b.add_argument("--out", required=True)
    g = sub.add_parser("grade")
    g.add_argument("--spec", required=True)
    g.add_argument("--task", required=True)
    g.add_argument("--workspace", required=True)
    args = ap.parse_args()
    base, tasks = load(args.spec)
    if args.command == "build":
        for task in tasks.values():
            print(build(task, base, args.repo, Path(args.out)))
    else:
        print(json.dumps(grade(tasks[args.task], base, Path(args.workspace).resolve()), indent=2))


if __name__ == "__main__":
    main()
