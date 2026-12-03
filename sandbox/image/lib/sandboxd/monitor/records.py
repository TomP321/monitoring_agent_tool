import json
import time
from collections.abc import Iterator, Sequence
from pathlib import Path

from ..common import Document, documents
from ..records import TaskState
from .config import (
    TASK_ID,
)
from .context import Context


class Records(Context):
    def all_stores(self) -> list[str]:
        """The sandbox's own records and those of every task's container."""
        try:
            return [self.config.store] + [
                str(Path(self.config.workers_store) / n)
                for n in sorted([entry.name for entry in Path(self.config.workers_store).iterdir()])
            ]
        except OSError:
            return [self.config.store]

    @staticmethod
    def _lines(folder: str, name: str, since: float | None) -> Iterator[Document]:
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
        self, name: str, since: float | None = None, stores: Sequence[str] | None = None
    ) -> Iterator[Document]:
        """Parsed lines of a stored record, oldest first; daily files older than `since` are skipped. `stores`:
        whose records (default: the sandbox's and every task container's, merged in time order)."""
        stores = self.all_stores() if stores is None else stores
        if len(stores) == 1:
            yield from self._lines(str(Path(stores[0]) / name), name, since)
            return
        yield from sorted(
            (e for st in stores for e in self._lines(str(Path(st) / name), name, since)), key=lambda e: e["t"]
        )

    def worker_state(self, tid: str) -> TaskState:
        """What the launcher wrote about a task's container: starts, turns, removed (None while it exists)."""
        try:
            with (Path(self.config.workers_src) / ".launcher" / (tid + ".json")).open(encoding="utf-8") as f:
                return TaskState.read(json.load(f))
        except (OSError, ValueError):
            return TaskState.read({})

    def session_tasks(self, d: str) -> list[str]:
        """The ids of the tasks a session started or continued (from its transcript)."""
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
            if (Path(self.config.workers_store) / t).is_dir() or (Path(self.config.workers_src) / t).is_dir()
        ]
