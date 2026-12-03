"""Incremental record file copying."""

import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from ..common import atomic_json
from .context import Monitor, event


@dataclass(init=False)
class Tail:
    """Position and open file of a mirrored record."""

    monitor: Monitor
    name: str
    path: Path
    dir: Path
    f: BinaryIO | None
    ino: int | None
    pos: int
    partial: bytes
    lines: int
    last: float | None

    def __init__(self, monitor: Monitor, name: str, path: str | Path, store: str | Path | None = None) -> None:
        self.monitor = monitor
        self.name, self.path = name, Path(path)
        self.dir = Path(store or monitor.config.store) / name
        self.dir.mkdir(exist_ok=True, parents=True)
        self.f: BinaryIO | None = None
        self.ino: int | None = None
        self.pos = 0
        self.partial = b""
        self.lines = 0
        self.last: float | None = None
        resume_tail(self)


def resume_tail(state: Tail) -> None:
    """Restore the file position if the source is unchanged."""
    try:
        with (state.dir / ".position").open(encoding="utf-8") as f:
            saved = json.load(f)
        st = state.path.stat()
        if saved["ino"] == st.st_ino and saved["pos"] <= st.st_size:
            state.f = state.path.open("rb")
            state.ino, state.pos = st.st_ino, saved["pos"]
            state.f.seek(state.pos)
    except (OSError, ValueError, KeyError):
        pass


def save_tail(state: Tail) -> None:
    """Persist the source position."""
    atomic_json(state.dir / ".position", {"ino": state.ino, "pos": state.pos - len(state.partial)})


def write_tail(state: Tail, contents: bytes) -> None:
    """Append complete lines to the mirrored record."""
    lines = (state.partial + contents).split(b"\n")
    state.partial = lines.pop()
    if not lines:
        return
    with (state.dir / time.strftime(f"{state.name}-%Y%m%d.jsonl")).open("ab") as out:
        out.write(b"\n".join(lines) + b"\n")
    state.lines += len(lines)
    state.last = time.time()


def poll_tail(state: Tail) -> None:
    """Copy new source lines and detect rotation."""
    if state.f is not None:
        contents = state.f.read()
        if contents:
            state.pos += len(contents)
            write_tail(state, contents)
        try:
            size = os.fstat(state.f.fileno()).st_size
        except OSError:
            size = state.pos
        if size < state.pos:
            event(state.monitor, "source_truncated", source=state.name, copied_bytes=state.pos, size_now=size)
            state.f.seek(0)
            state.pos, state.partial = 0, b""
    try:
        st = state.path.stat()
    except OSError:
        st = None
    if st is None:
        if state.f is not None and state.pos > 0 and not state.path.with_name(state.path.name + ".1").exists():
            event(state.monitor, "source_removed", source=state.name, copied_bytes=state.pos)
        if state.f is not None:
            state.f.close()
            state.f = state.ino = None
            state.pos = 0
        return
    if state.f is None or st.st_ino != state.ino:
        if state.f is not None:
            state.f.close()
        try:
            state.f = state.path.open("rb")
        except OSError:
            state.f = None
            return
        state.ino, state.pos, state.partial = os.fstat(state.f.fileno()).st_ino, 0, b""
    save_tail(state)
