"""Journal append and file rotation."""

import json
import os
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .common import Entry, default_path


@dataclass(init=False, slots=True)
class Journal:
    """State of a journal writer."""

    enabled: bool
    text: bool
    max_bytes: int
    keep: int
    path: str
    warn: Callable[[str], None]
    lock: threading.Lock
    failing: bool

    def __init__(
        self, cfg: Mapping[str, Any], path: str | Path | None = None, warn: Callable[[str], None] | None = None
    ) -> None:
        self.enabled = bool(cfg.get("journal", True))
        self.text = bool(cfg.get("journal_text", True))
        try:
            self.max_bytes = int(max(0.01, float(cfg.get("journal_max_mb") or 5)) * 1_000_000)
            self.keep = max(0, int(cfg.get("journal_keep", 4)))
        except (TypeError, ValueError):
            self.max_bytes, self.keep = 5_000_000, 4
        self.path = str(path or default_path())
        self.warn = warn or (lambda msg: None)
        self.lock = threading.Lock()
        self.failing = False

    def write(self, entry: Entry) -> None:
        """Append an entry using the writer state."""
        write(self, entry)


def write(journal: Journal, entry: Entry) -> None:
    """Append one entry. Never raises: a full disk must not stop the tool (the daemon log says so once)."""
    if not journal.enabled:
        return
    try:
        line = json.dumps(entry, ensure_ascii=False, separators=(",", ":"), default=str) + "\n"
        with journal.lock:
            rotate(journal, len(line.encode("utf-8", "replace")))
            fd = os.open(journal.path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            with os.fdopen(fd, "a", encoding="utf-8", errors="replace") as f:
                f.write(line)
        journal.failing = False
    except Exception as e:
        if not journal.failing:
            journal.failing = True
            journal.warn(f"activity journal: cannot write {journal.path}: {e!r} (operations are not being recorded)")


def rotate(journal: Journal, incoming: int) -> None:
    """Rotate files before an append crosses the configured size."""
    try:
        if Path(journal.path).stat().st_size + incoming <= journal.max_bytes:
            return
    except OSError:
        return
    if journal.keep == 0:
        Path(journal.path).unlink()
        return
    for i in range(journal.keep, 0, -1):
        src = journal.path if i == 1 else f"{journal.path}.{i - 1}"
        if Path(src).exists():
            Path(src).replace(f"{journal.path}.{i}")
