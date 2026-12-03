"""Persistent record types and readers."""

import json
import time
from collections.abc import Iterator, Sequence
from pathlib import Path

from ..common import Document, documents
from ..records import TaskState
from .configuration import (
    TASK_ID,
)
from .context import Monitor


def all_stores(state: Monitor) -> list[str]:
    """List all mirrored record stores."""
    try:
        return [state.config.store] + [
            str(Path(state.config.workers_store) / n)
            for n in sorted([entry.name for entry in Path(state.config.workers_store).iterdir()])
        ]
    except OSError:
        return [state.config.store]


def daily_lines(folder: str, name: str, since: float | None) -> Iterator[Document]:
    """Read daily record files within the requested period."""
    try:
        names = sorted(n for n in [entry.name for entry in Path(folder).iterdir()] if n.endswith(".jsonl"))
    except OSError:
        return
    first = time.strftime(f"{name}-%Y%m%d.jsonl", time.localtime(since - 86400)) if since else ""
    for n in names:
        if n < first:
            continue
        with (Path(folder) / n).open(encoding="utf-8", errors="replace") as f:
            for e in documents(f):
                if isinstance(e.get("t"), (int, float)):
                    yield e


def stored_lines(
    state: Monitor, name: str, since: float | None = None, stores: Sequence[str] | None = None
) -> Iterator[Document]:
    """Read merged stored records in timestamp order."""
    stores = all_stores(state) if stores is None else stores
    if len(stores) == 1:
        yield from daily_lines(str(Path(stores[0]) / name), name, since)
        return
    yield from sorted(
        (e for st in stores for e in daily_lines(str(Path(st) / name), name, since)), key=lambda e: e["t"]
    )


def worker_state(state: Monitor, tid: str) -> TaskState:
    """Read the persistent worker state."""
    try:
        with (Path(state.config.workers_src) / ".launcher" / (tid + ".json")).open(encoding="utf-8") as f:
            return TaskState.read(json.load(f))
    except (OSError, ValueError):
        return TaskState.read({})


def session_tasks(state: Monitor, d: str) -> list[str]:
    """Find the task identifiers in a session transcript."""
    found = []
    try:
        with (Path(d) / "log" / "transcript.jsonl").open(encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if e.get("tool") != "task" and e.get("name") != "task":
                    continue
                for tid in TASK_ID.findall(line):
                    if tid not in found:
                        found.append(tid)
    except OSError:
        pass
    return [
        t
        for t in found
        if (Path(state.config.workers_store) / t).is_dir() or (Path(state.config.workers_src) / t).is_dir()
    ]
