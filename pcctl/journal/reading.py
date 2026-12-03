"""Read, follow and tail journal files."""

import json
import os
import re
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO

from .common import Entry, default_path


def files(path: str | Path | None = None) -> list[str]:
    """Journal files, oldest first."""
    path = str(path or default_path())
    directory, filename = os.path.split(path)
    old: list[tuple[int, str]] = []
    for candidate in Path(directory).iterdir() if directory and Path(directory).is_dir() else []:
        m = re.fullmatch(re.escape(filename) + r"\.(\d+)", candidate.name)
        if m:
            old.append((int(m.group(1)), os.path.join(directory, candidate.name)))  # noqa: PTH118 - retain the original path spelling
    out = [p for unused_number, p in sorted(old, reverse=True)]
    if Path(path).exists():
        out.append(str(path))
    return out


@dataclass(frozen=True, slots=True)
class JournalEntry:
    """A decoded activity entry, retaining the complete historical wire record."""

    timestamp: int | float
    operation: object
    fields: Entry


def parse_entry(line: str) -> JournalEntry | None:
    """Decode the stable entry fields while retaining unknown fields."""
    try:
        record = json.loads(line)
    except ValueError:
        return None
    if not isinstance(record, dict) or "op" not in record:
        return None
    stamp = record.get("t")
    if not isinstance(stamp, (int, float)):
        return None
    return JournalEntry(stamp, record["op"], record)


def parse_line(line: str) -> Entry | None:
    """Decode one entry for callers that consume the historical JSON object."""
    entry = parse_entry(line)
    return entry.fields if entry is not None else None


def read_file(path: str | Path) -> list[Entry]:
    """Read the valid entries from a journal file."""
    try:
        with Path(path).open(encoding="utf-8", errors="replace") as f:
            return [entry.fields for entry in map(parse_entry, f) if entry is not None]
    except OSError:
        return []


def collect(
    keep: Callable[[Entry], bool] | None = None,
    limit: int = 0,
    since: float | None = None,
    path: str | Path | None = None,
) -> list[Entry]:
    """Read matching entries oldest first, optionally limiting the result."""
    out: list[Entry] = []
    for name in reversed(files(path)):
        try:
            if since is not None and Path(name).stat().st_mtime < since:
                break
        except OSError:
            continue
        out[0:0] = [e for e in read_file(name) if keep is None or keep(e)]
        if limit and len(out) >= limit:
            break
    return out[-limit:] if limit else out


def follow(path: str | Path | None = None, poll: float = 0.3) -> Iterator[Entry]:
    """Yield entries appended from now on, forever (survives rotation and a journal that does not exist yet)."""
    path = path or default_path()
    f: TextIO | None = None
    replacement: TextIO | None = None
    buf = ""
    try:
        try:
            f = Path(path).open(encoding="utf-8", errors="replace")  # noqa: SIM115 - follow holds the file across yields
            f.seek(0, os.SEEK_END)
        except FileNotFoundError:
            pass
        while True:
            if f is None:
                try:
                    f = Path(path).open(encoding="utf-8", errors="replace")  # noqa: SIM115 - reopen after rotation
                    buf = ""
                except FileNotFoundError:
                    time.sleep(poll)
                    continue
            chunk = f.read()
            if not chunk:
                try:
                    replacement = Path(path).open(encoding="utf-8", errors="replace")  # noqa: SIM115 - keep the replacement inode
                except FileNotFoundError:
                    time.sleep(poll)
                    continue
                if os.fstat(replacement.fileno()).st_ino == os.fstat(f.fileno()).st_ino:
                    replacement.close()
                    replacement = None
                    time.sleep(poll)
                    continue
                chunk = f.read()
            buf += chunk
            *lines, buf = buf.split("\n")
            if replacement is not None:
                f.close()
                f, replacement, buf = replacement, None, ""
            for line in lines:
                e = parse_line(line)
                if e is not None:
                    yield e
    finally:
        if f is not None:
            f.close()
        if replacement is not None:
            replacement.close()


@dataclass(init=False, slots=True)
class Tailer:
    """State of a non-blocking journal reader."""

    path: Path
    f: TextIO | None
    buf: str
    from_start: bool

    def __init__(self, path: str | Path | None = None, *, from_start: bool = False) -> None:
        self.path = Path(path or default_path())
        self.f, self.buf, self.from_start = None, "", from_start
        self.open(first=True)

    def open(self, *, first: bool = False) -> None:
        """Open the current file, seeking to the end on the first poll when requested."""
        open_tail(self, first=first)

    def poll(self) -> list[Entry]:
        """Read appended entries without blocking."""
        return poll_tail(self)

    def close(self) -> None:
        """Close the held journal file."""
        close_tail(self)


def open_tail(tailer: Tailer, *, first: bool = False) -> None:
    """Open the current file, seeking to the end on the first poll when requested."""
    try:
        tailer.f, tailer.buf = tailer.path.open(encoding="utf-8", errors="replace"), ""
        if first and not tailer.from_start:
            tailer.f.seek(0, os.SEEK_END)
    except OSError:
        tailer.f = None


def poll_tail(tailer: Tailer) -> list[Entry]:
    """Read appended entries without blocking."""
    out: list[Entry] = []
    for unused_attempt in range(2):  # at most: finish the old file, then read the one that replaced it
        if tailer.f is None:
            tailer.open()
            if tailer.f is None:
                return out
        chunk = tailer.f.read()
        if chunk:
            tailer.buf += chunk
            *lines, tailer.buf = tailer.buf.split("\n")
            out.extend(e for e in map(parse_line, lines) if e is not None)
        try:
            rotated = tailer.path.stat().st_ino != os.fstat(tailer.f.fileno()).st_ino
        except OSError:
            rotated = True
        if not rotated:
            break
        tailer.f.close()
        tailer.f = None
    return out


def close_tail(tailer: Tailer) -> None:
    """Close the held journal file."""
    if tailer.f is not None:
        tailer.f.close()
        tailer.f = None
