"""The kit's game folders and the paper filter."""
import gzip
import json
import re
from pathlib import Path

import pytest

from rleval import papers

ROOT = Path(__file__).resolve().parents[1]
FOLDERS = sorted((ROOT / "kit/games").glob("*/game.json"))
GAMES = [p for p in FOLDERS if not json.loads(p.read_text()).get("measured")]
MEASURED = [p for p in FOLDERS if p not in GAMES]


@pytest.mark.parametrize("path", GAMES, ids=lambda p: p.parent.name)
def test_game_settings_are_complete(path):
    game = json.loads(path.read_text())
    for name in ("duel", "paired", game["referee"], *game["files"]):
        assert (ROOT / f"rleval/{name}.py").is_file()
    assert game["filter"] and all(re.compile(p) for p in game["filter"])
    for task in game["tasks"].values():
        assert ("ladder" in task) != ("baseline" in task)
        if "ratings" in task:
            rungs = {p.stem for p in (path.parent / task["ladder"]).glob("*.json")}
            assert rungs == set(json.loads((path.parent / task["ratings"]).read_text()))


@pytest.mark.parametrize("path", GAMES, ids=lambda p: p.parent.name)
def test_every_game_has_its_four_layers(path):
    name, game = path.parent.name, json.loads(path.read_text())
    if "scratch" in game["tasks"]:
        assert "ladder" in game["tasks"]["scratch"]
    else:  # a second starting point for another game's bots: the improve task checks the gain on an opponent it never names
        assert all("unseen" in task for task in game["tasks"].values()) and "test" in game
    assert all("baseline" in task for kind, task in game["tasks"].items() if kind != "scratch")
    assert game["filter"]
    row = next(r for r in (ROOT / "kit/games/README.md").read_text().splitlines() if r.startswith(f"| {name} |"))
    referee, _, improve, library = (cell.strip() for cell in row.strip("|").split("|")[1:])
    assert referee == f"`{game['referee']}`" and library == "yes"
    assert set(re.findall(r"`(\w+)`", improve)) == set(game["tasks"]) - {"scratch"}


@pytest.mark.parametrize("path", MEASURED, ids=lambda p: p.parent.name)
def test_measured_tasks_are_complete(path):
    name, game = path.parent.name, json.loads(path.read_text())
    assert game["referee"] in game["files"] and all((ROOT / f"rleval/{f}.py").is_file() for f in game["files"])
    assert game["filter"] and all(re.compile(p) for p in game["filter"])
    for kind, task in game["tasks"].items():
        assert {"start", "baseline", "claim"} <= set(task) and not {"reference", "answers"} <= set(task)
        assert "answers" in task or game["count"] in ("--rounds", "--games")  # without a reference, the result is the speed-up itself
        assert not task.get("answers", "").startswith(task["start"])  # the agent must not get them
        assert f"`{name}/{kind}`" in (ROOT / "kit/README.md").read_text()


def test_the_kit_code_names_no_game():
    code = (ROOT / "kit/box/box.py").read_text().lower()
    assert not [p.parent.name for p in FOLDERS if re.search(rf"[\"'/_]{p.parent.name}[\"'/_]", code)]


def matches(game, text):
    patterns = json.loads((ROOT / f"kit/games/{game}/game.json").read_text())["filter"]
    return any(re.search(p, text, re.I) for p in patterns)


@pytest.mark.parametrize("game,text,expected", [
    ("go", "Mastering the game of Go with deep neural networks", True), ("go", "AlphaGo Zero", True),
    ("go", "strong play in 9x9 boards", True), ("go", "chess, shogi and Go", True),
    ("go", "we go on to show that policies go further", False), ("go", "a 3x3 convolution on 19 layers", False),
    ("shengji", "Learning to play Tractor, a trick-taking game", True), ("shengji", "a tractor-trailer controller", False),
    ("shengji", "DouZero masters DouDizhu", False), ("catan", "Settlers of Catan", True)])
def test_filters(game, text, expected):
    assert matches(game, text) == expected


def test_library_leaves_out_papers_about_the_game(tmp_path):
    rows = [dict(id="1", year=2020, title="Catan bots", abstract="x", text="y"),
            dict(id="2", year=2021, title="Planning", abstract="x", text="Catan. " * 3),
            dict(id="cs/3", year=2022, title="Values", abstract="x", text="unlike Catan")]
    with gzip.open(tmp_path / "l.gz", "wt") as f:
        f.writelines(json.dumps(r) + "\n" for r in rows)
    assert papers.write(tmp_path / "l.gz", [r"\bcatan\b"], tmp_path / "out") == (1, 2)
    assert (tmp_path / "out/text/cs_3.txt").exists()
    assert len((tmp_path / "out/index.tsv").read_text().splitlines()) == 2


def test_references_are_cut():
    text = "Body text. " * 20 + "\nReferences\nSilver. Mastering the game of Go."
    assert "Silver" not in papers.without_references(text)
