"""19x19 Go: the 9x9 referee on the bigger board. Each test runs in its own process, because both sizes use the name go9."""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run(code):
    subprocess.run([sys.executable, "-c", code], cwd=ROOT / "rleval", check=True)


def test_the_rules_differ_only_in_size():
    small, big = ((ROOT / f"rleval/{n}.py").read_text().split('"""')[2].splitlines() for n in ("go9", "go19"))
    assert [(a, b) for a, b in zip(small, big, strict=True) if a != b] == [
        ("SIZE, KOMI, MAX_MOVES = 9, 7.0, 250", "SIZE, KOMI, MAX_MOVES = 19, 7.0, 600")]


def test_board_and_score():
    run("from go19 import *; g = Game(); assert PASS == 361 and g.score() == -7; g.play(180); assert g.score() == 361 - 7")


def test_engine_names_for_points():
    code = ("import sys; sys.path.insert(0, '../kit/games/go19'); import go19; sys.modules['go9'] = go19; from engine_bot import point, vertex; "
            "assert all(point(vertex(m)) == m for m in range(362)); assert vertex(0) == 'A19' and vertex(8) == 'J19' and vertex(360) == 'T1'")
    run(code)


def test_a_match_uses_the_big_board(tmp_path):
    side = tmp_path / "random.json"
    side.write_text(json.dumps({"tree": str(ROOT / "rleval"), "policy": "x", "factory": "go_random_bot:make_bot"}))
    out = tmp_path / "o.jsonl"
    subprocess.run([sys.executable, "-m", "rleval.go19_match", "--baseline", side, "--candidate", side, "--seed0", "5", "--pairs", "1",
                    "--out", out], cwd=ROOT, check=True, capture_output=True)
    row = json.loads(out.read_text())
    assert max(map(max, row["moves"])) > 81 and all(len(m) > 250 for m in row["moves"]) and not any(row["faults"].values())


def test_an_engine_that_dies_is_restarted(tmp_path):
    engine = tmp_path / "engine.py"
    engine.write_text("""import os, sys
for n, line in enumerate(sys.stdin):
    if n > 12: os._exit(1)
    print('= ' + ('pass' if 'genmove' in line else '') + '\\n', flush=True)
""")
    code = f"""if 1:
        import sys; sys.path.insert(0, '../kit/games/go19'); import go19; sys.modules['go9'] = go19
        import engine_bot; engine_bot.command = lambda *a: [sys.executable, {str(engine)!r}]
        for seed in range(3):
            game, bot = go19.Game(), engine_bot.make_bot('kata:x:1', seed)
            for point in range(8):
                game.play(point * 2)
                assert bot.choose(game.copy()) == go19.PASS"""
    run(code)
