"""Session lifecycle and attachment storage."""

import json
import os
import re
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .. import configuration as config
from .common import Wire, stamp
from .transcript import record


def default_root() -> str:
    """Resolve the session folder when a standalone record is opened."""
    return os.environ.get("PCCTL_SESSIONS_DIR") or str(Path(config.STATE_DIR) / "sessions")


@dataclass(init=False)
class SessionLog:
    """State of one remote client session log."""

    id: str
    dir: str
    lock: threading.Lock
    n: int
    fetch: Callable[[str], bytes] | None
    meta: Wire
    ok: bool

    def __init__(
        self,
        sid: str | None = None,
        key_name: str | None = None,
        peer: str | None = None,
        root: str | Path | None = None,
    ) -> None:
        self.id = sid if sid and re.fullmatch(r"[0-9a-f-]{36}", sid) else str(uuid.uuid4())
        self.dir = str(Path(root or default_root()) / self.id)
        self.lock = threading.Lock()
        self.n = 0
        self.fetch = None  # path -> bytes, for a file made in the session's own container
        self.meta = {
            "id": self.id,
            "key": key_name,
            "peer": peer,
            "client": None,
            "started": time.time(),
            "started_at": stamp(),
            "last": time.time(),
            "ended": None,
            "calls": 0,
            "tools": {},
            "busy": 0,
            "busy_since": None,
        }
        self.ok = True
        try:
            for sub in ("screenshot", "video", "input", "output", "log", "messages"):
                (Path(self.dir) / sub).mkdir(parents=True, exist_ok=True)
            self.save()
            self.md(f"# Session {self.id}\n\nStarted {self.meta['started_at']} · API key `{key_name}` · from {peer}\n")
        except OSError:
            self.ok = False  # never let the record stop the work

    def save(self) -> None:
        """Atomically replace the session metadata."""
        save(self)

    def md(self, text: str) -> None:
        """Append text to the human-readable transcript."""
        md(self, text)

    def put(self, rel: str, data: bytes) -> str:
        """Write an attachment without overwriting a previous copy."""
        return put(self, rel, data)

    def client(self, info: Wire) -> None:
        """Record the connecting client identity."""
        record_client(self, info)

    def end(self) -> None:
        """Mark the session closed by its client."""
        end(self)

    def begin(self, name: object) -> None:
        """Mark the session busy before beginning a potentially long call."""
        begin(self, name)

    def finish(self) -> None:
        """A call has ended (also when it failed before being recorded)."""
        finish(self)

    def finish_locked(self) -> None:
        """Decrement the busy count while holding the session lock."""
        finish_locked(self)

    def call(self, name: object, args: object, result: Wire, ms: float) -> None:
        """Record a completed call, without interrupting its response."""
        record_call(self, name, args, result, ms)


def save(log: SessionLog) -> None:
    """Atomically replace the session metadata."""
    tmp = Path(log.dir) / "session.json.tmp"
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(log.meta, f, indent=1, ensure_ascii=False)
    tmp.replace(Path(log.dir) / "session.json")


def md(log: SessionLog, text: str) -> None:
    """Append text to the human-readable transcript."""
    with (Path(log.dir) / "messages" / "transcript.md").open("a", encoding="utf-8") as f:
        f.write(text + "\n")


def put(log: SessionLog, rel: str, data: bytes) -> str:
    """Write an attachment without overwriting a previous copy."""
    path = str(Path(log.dir) / rel)
    base, ext = os.path.splitext(path)  # noqa: PTH122 - preserve the existing collision suffix rules
    k = 1
    while Path(path).exists():  # never overwrite: a file sent twice is kept twice
        k += 1
        path = f"{base}-{k}{ext}"
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with Path(path).open("wb") as f:
        f.write(data)
    return os.path.relpath(path, log.dir)


def record_client(log: SessionLog, info: Wire) -> None:
    """Record the connecting client identity."""
    if not log.ok:
        return
    with log.lock:
        log.meta["client"] = {"name": info.get("name"), "version": info.get("version")}
        log.save()
        log.md(f"Client: **{info.get('name') or '?'}** {info.get('version') or ''}\n")


def end(log: SessionLog) -> None:
    """Mark the session closed by its client."""
    if not log.ok:
        return
    with log.lock:
        log.meta["ended"] = time.time()
        log.meta["ended_at"] = stamp()
        log.save()
        log.md(f"\n---\nSession closed by the client at {log.meta['ended_at']}.")


def begin(log: SessionLog, name: object) -> None:
    """Mark the session busy before beginning a potentially long call."""
    if not log.ok:
        return
    try:
        with log.lock:
            log.meta["busy"] = log.meta.get("busy", 0) + 1
            if log.meta["busy"] == 1:
                log.meta["busy_since"] = time.time()
            log.meta["busy_tool"] = name
            log.save()
    except Exception:
        pass


def finish(log: SessionLog) -> None:
    """A call has ended (also when it failed before being recorded)."""
    if not log.ok:
        return
    try:
        with log.lock:
            log.finish_locked()
            log.save()
    except Exception:
        pass


def finish_locked(log: SessionLog) -> None:
    """Decrement the busy count while holding the session lock."""
    log.meta["busy"] = max(log.meta.get("busy", 0) - 1, 0)
    if not log.meta["busy"]:
        log.meta["busy_since"] = None
        log.meta.pop("busy_tool", None)


def record_call(log: SessionLog, name: object, args: object, result: Wire, ms: float) -> None:
    """Record a completed call, without interrupting its response."""
    if not log.ok:
        return
    try:
        with log.lock:
            if log.meta.get("busy"):
                log.finish_locked()
            record(log, name, args if isinstance(args, dict) else {}, result, ms)
    except Exception:  # the record is best effort; the client gets its answer anyway
        pass
