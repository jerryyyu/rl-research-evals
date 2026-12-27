"""Paired 19x19 Go matches between two bots.

    python -m rleval.go19_match --baseline opponent.json --candidate side.json \\
        --seed0 N --pairs 100 --workers 8 --out runs/match.jsonl

go_match.py is the referee and says how pairs, faults and time limits work. This runs it on the rules in go19.py.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import go19  # noqa: E402

sys.modules["go9"] = go19  # go_match and go_random_bot import their rules under this name
from rleval import go_match  # noqa: E402

go_match.GoSide.worker = Path(__file__).with_name("go19_worker.py")

if __name__ == "__main__":
    go_match.main()
