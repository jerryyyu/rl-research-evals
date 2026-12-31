"""What codex_agent and agy_agent have in common: reading the agent's log, and keeping its login safe."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Collection, Iterable, Iterator
from pathlib import Path
from typing import Any, BinaryIO, TypeAlias, TypeGuard

Tokens: TypeAlias = dict[str, int]


def is_object(value: object) -> TypeGuard[dict[str, Any]]:
    return isinstance(value, dict)


def fields(value: object) -> dict[str, Any]:
    """A JSON object's fields. Anything else has none."""
    return value if is_object(value) else {}


def rows(path: Path) -> Iterator[dict[str, Any]]:
    """The JSON objects in a log so far."""
    if not path.exists():
        return
    with open(path, errors="replace") as f:
        for line in f:
            try:
                yield fields(json.loads(line))
            except ValueError:
                continue


def whole_lines(f: BinaryIO, start: int) -> Iterator[bytes]:
    f.seek(start)
    for line in f:
        if not line.endswith(b"\n"):
            return
        yield line


def token_counts(row: dict[str, Any], names: tuple[str, ...]) -> Tokens | None:
    """The token counts in a row, or None if they are not ones the agent's program would write."""
    found = {k: row.get(k, 0) for k in names}
    return found if all(type(v) is int and v >= 0 for v in found.values()) else None


def one_line(text: str) -> str:
    return re.sub(r"\s+", " ", text)


def secrets(text: str) -> list[bytes]:
    """Every long string in a login file, so copies of it can be found."""

    def walk(value: object) -> Iterator[bytes]:
        for part in fields(value).values():
            yield from walk(part)
        if isinstance(value, str) and len(value) >= 40:
            yield value.encode()

    return list(walk(json.loads(text)))


def reclaim(path: Path, login: Path, older: Callable[[str], bool] = lambda _: False) -> None:
    """Remove a lent login. The agent's program may have renewed it, so keep it unless it is ``older`` than ours."""
    if path.is_file() and not path.is_symlink():
        try:
            text = path.read_text()
            if fields(json.loads(text)) and secrets(text) and not older(text):
                new = login.with_name(f"{login.name}.new")
                new.touch(mode=0o600)
                new.chmod(0o600)
                new.write_text(text)
                new.replace(login)
        except ValueError:
            pass
    path.unlink(missing_ok=True)


def scrub(
    folders: Iterable[Path], known: Collection[bytes], block: int = 1 << 24, token: re.Pattern[bytes] | None = None
) -> list[str]:
    """Blank any copy of the login the agent left in its files, and all that looks like a ``token``. Returns the files
    changed."""
    changed: list[str] = []
    for folder in folders:
        for path in folder.rglob("*"):
            if path.is_symlink() or not path.is_file():
                continue
            with open(path, "r+b") as f:
                if blank(f, known, block, token) and path.name not in changed:
                    changed.append(path.name)
    return changed


def blank(f: BinaryIO, known: Collection[bytes], block: int, token: re.Pattern[bytes] | None) -> bool:
    """Reads in blocks that overlap, because an agent can leave gigabytes of training data."""
    size = block + max(4096, *map(len, known), 0)
    start, changed = 0, False
    while data := f.read(size):
        last = len(data) < size
        # A token that starts in the overlap is left to the next read, which sees all of it.
        clean = without(data, known, token, len(data) if last else block)
        if clean != data:
            changed = True
            f.seek(start)
            f.write(clean)
        if last:
            break
        start += block
        f.seek(start)
    return changed


def without(data: bytes, known: Collection[bytes], token: re.Pattern[bytes] | None, end: int) -> bytes:
    for secret in known:
        data = data.replace(secret, b"x" * len(secret))
    return token.sub(lambda m: b"x" * len(m[0]) if m.start() < end else m[0], data) if token else data
