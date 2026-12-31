#!/usr/bin/env python3
"""Turn a finished bot into a private opponent for the from-scratch task of the same game.

    ./add-opponent.py GAME BOT.tar.gz NAME      e.g. ./add-opponent.py catan bot.tar.gz 6-agent-a

BOT.tar.gz is the file a run saves. NAME starts with its place in the order, weakest first. Only the source
folder that side.json names is kept. Everything goes to private/, which git ignores.
"""

import json
import re
import shutil
import sys
import tarfile
import tempfile
from pathlib import Path

KIT = Path(__file__).resolve().parent


def main() -> None:
    if len(sys.argv) != 4:
        raise SystemExit(__doc__)
    game, bot, name = sys.argv[1:]
    private, settings = KIT / "private/games" / game, KIT / "games" / game / "game.json"
    if not re.fullmatch(r"\d+-[a-z0-9-]+", name):
        raise SystemExit("NAME must look like 6-agent-a")
    if not settings.is_file() or not (private / "trees.tar.gz").is_file():
        raise SystemExit(f"No private files for {game!r}.")
    if "ratings" in json.loads(settings.read_text())["tasks"]["scratch"]:
        raise SystemExit(f"{game} opponents need a measured rating, so they can't be added this way.")
    if (private / f"ladder/{name}.json").exists():
        raise SystemExit(f"{name} exists already.")
    with tempfile.TemporaryDirectory(dir=private) as folder:
        tmp = Path(folder)
        with tarfile.open(bot) as t:
            t.extractall(tmp / "bot", filter="data")
        found = sorted((tmp / "bot").glob("side.json")) + sorted((tmp / "bot").glob("*/side.json"))
        if not found:
            raise SystemExit("There is no side.json in that file.")
        root, side = found[0].parent.resolve(), json.loads(found[0].read_text())
        source = (root / side["tree"]).resolve()
        if not source.is_dir() or not source.is_relative_to(root):
            raise SystemExit("side.json names a source folder that is not in the file.")
        with tarfile.open(private / "trees.tar.gz") as t:
            t.extractall(tmp / "all", filter="data")
        shutil.copytree(source, tmp / "all/trees/opponents" / name, ignore=shutil.ignore_patterns("__pycache__"))
        with tarfile.open(tmp / "new.tar.gz", "w:gz") as t:
            t.add(tmp / "all/trees", "trees")
        (tmp / "new.tar.gz").replace(private / "trees.tar.gz")
    (private / "ladder").mkdir(exist_ok=True)
    (private / f"ladder/{name}.json").write_text(json.dumps({**side, "tree": f"../trees/opponents/{name}"}, indent=1))
    print(f"Added {name} to {game}. `up` checks that it plays; if it does not, {game} is switched off there.")


if __name__ == "__main__":
    main()
