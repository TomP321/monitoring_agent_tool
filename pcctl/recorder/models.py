"""Typed recorder data and desktop protocol boundary."""

import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..desktop import Monitor
from .encoders import format_of

MIN_FREE_BYTES = 300_000_000
MAX_ACTIVE = 4
FINISHED_KEPT = 30

type Wire = dict[str, Any]


@dataclass(init=False)
class Recording:
    """State and wire description of one video recording."""

    id: str
    monitor: Monitor
    path: Path
    path_text: str
    fps: int
    limit_s: float
    size: tuple[int, int]
    who: Wire | None
    client: str | None
    format: str
    codec: str | None
    started: float
    t0: float
    first_frame_t: float | None
    last_frame_t: float | None
    frames: int
    ended: float | None
    stop_reason: str | None
    stopped_by: object
    reason: str | None
    error: str | None
    pipeline: Any
    sc: str | None
    sub: int | None
    done: threading.Event
    watch: bool

    def __init__(
        self,
        rid: str,
        monitor: Monitor,
        path: str,
        fps: int,
        limit_s: float,
        size: tuple[int, int],
        who: Wire | None,
        client: str | None,
    ) -> None:
        self.id, self.monitor, self.path_text, self.fps, self.limit_s = rid, monitor, path, fps, limit_s
        self.path = Path(path)
        self.size = size
        self.who, self.client = who, client
        self.format, self.codec = format_of(path) or "webm", None
        self.started = time.time()
        self.t0 = time.monotonic()
        self.first_frame_t = self.last_frame_t = None
        self.frames = 0
        self.ended = None
        self.stop_reason = None
        self.stopped_by = None
        self.reason = None
        self.error = None
        self.pipeline = None
        self.sc = None
        self.sub = None
        self.done = threading.Event()
        self.watch = False

    def info(self) -> Wire:
        """Return recording metadata in its historical shape."""
        return recording_info(self)


def recording_info(rec: Recording) -> Wire:
    """Render one recording metadata object."""
    end = rec.ended if rec.ended is not None else time.monotonic()
    try:
        size = rec.path.stat().st_size
    except OSError:
        size = 0
    out: Wire = {
        "id": rec.id,
        "active": rec.ended is None,
        "monitor": rec.monitor.index,
        "connector": rec.monitor.connector,
        "path": rec.path_text,
        "format": rec.format,
        "codec": rec.codec,
        "fps": rec.fps,
        "width": rec.size[0],
        "height": rec.size[1],
        "started": round(rec.started, 3),
        "seconds": round(end - rec.t0, 2),
        "limit_s": rec.limit_s,
        "frames": rec.frames,
        "bytes": size,
    }
    if rec.reason:
        out["reason"] = rec.reason
    if rec.error:
        out["error"] = rec.error
    if rec.who:
        out["agent"] = rec.who.get("key") or rec.who.get("kind")
    if rec.watch:
        out["watch"] = True
    return out
