"""Give an agent a library of research papers, without the ones about its own game.

    python -m rleval.papers library.jsonl.gz kit/games/go/game.json out/papers

The library has one JSON object per line: id, year, title, abstract and text (its reference list
removed). game.json's "filter" holds patterns that name the game, matched in any letter case. A paper is
left out if its title or abstract matches once, or its text MENTIONS times: a passing remark is allowed.
"""

from __future__ import annotations

import gzip
import json
import re
import sys
from pathlib import Path
from typing import TypedDict

MENTIONS = 3


class Paper(TypedDict):
    id: str
    year: int
    title: str
    abstract: str
    text: str


def about(paper: Paper, patterns: list[re.Pattern[str]]) -> bool:
    head = f"{paper['title']}\n{paper['abstract']}"
    mentions = sum(len(p.findall(paper["text"])) for p in patterns)
    return mentions >= MENTIONS or any(p.search(head) for p in patterns)


def without_references(text: str) -> str:
    """Cut the reference list, whose titles would trip the filter. Appendices after it go too."""
    found = [m.start() for m in re.finditer(r"^\s*(?:\d+\.?\s*)?(?:references|bibliography)\s*$", text, re.I | re.M)]
    late = [i for i in found if i > len(text) * 0.3]
    return text[: late[0]] if late else text


def write(library: Path, patterns: list[str], out: Path) -> tuple[int, int]:
    """(kept, removed)"""
    compiled = [re.compile(p, re.I) for p in patterns]
    (out / "text").mkdir(parents=True)
    kept = removed = 0
    with (
        gzip.open(library, "rt") as papers,
        open(out / "index.tsv", "w") as index,
        open(out / "abstracts.txt", "w") as abstracts,
    ):
        print("file\tyear\ttitle", file=index)
        for line in papers:
            paper: Paper = json.loads(line)
            if about(paper, compiled):
                removed += 1
                continue
            name = f"text/{re.sub(r'[^0-9A-Za-z.-]', '_', paper['id'])}.txt"
            print(name, paper["year"], paper["title"], sep="\t", file=index)
            print(f"{name}  {paper['title']} ({paper['year']})\n{paper['abstract']}\n", file=abstracts)
            (out / name).write_text(paper["text"])
            kept += 1
    return kept, removed


def main() -> None:
    library, game, out = map(Path, sys.argv[1:])
    kept, removed = write(library, json.loads(game.read_text())["filter"], out)
    print(f"{kept} papers kept, {removed} left out")


if __name__ == "__main__":
    main()
