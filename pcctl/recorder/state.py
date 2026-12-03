"""Recorder state and compatibility entry points."""

import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from ..desktop import Desktop
from . import lifecycle, paths, pipeline
from .models import Recording, Wire


@dataclass(init=False)
class Recorder:
    """Bookkeeping shared by the daemon and recording watchers."""

    desktop: Desktop
    cfg: Mapping[str, Any]
    log: Callable[[str], None]
    on_finish: Callable[[Recording], None]
    lock: threading.Lock
    active: dict[str, Recording]
    finished: list[Recording]
    n: int

    def __init__(
        self,
        desktop: Desktop,
        cfg: Mapping[str, Any],
        log: Callable[[str], None],
        on_finish: Callable[[Recording], None] | None = None,
    ) -> None:
        self.desktop, self.cfg, self.log = desktop, cfg, log
        self.on_finish = on_finish or (lambda rec: None)
        self.lock = threading.Lock()
        self.active = {}
        self.finished = []
        self.n = 0

    def directory(self) -> str:
        """Return the destination directory."""
        return paths.directory(self)

    def start(
        self,
        monitor: int | str | None = None,
        fps: int | None = None,
        seconds: float | None = None,
        max_side: int | None = None,
        path: str | None = None,
        who: Wire | None = None,
        client: str | None = None,
        format: str | None = None,
        watch: bool = False,  # noqa: FBT001, FBT002 - preserve legacy positional arguments
    ) -> Wire:
        """Start a recording."""
        return lifecycle.start(self, monitor, fps, seconds, max_side, path, who, client, format, watch=watch)

    def launch(self, rec: Recording, scale: str, chains: list[tuple[str, str]]) -> None:
        """Launch a recording."""
        pipeline.launch(self, rec, scale, chains)

    def watch_recording(self, rec: Recording) -> None:
        """Watch one running pipeline."""
        pipeline.watch_recording(self, rec)

    def finish(self, rec: Recording, reason: str, error: str | None = None) -> None:
        """Finish a recording."""
        lifecycle.finish(self, rec, reason, error)

    def teardown(self, rec: Recording) -> None:
        """Release a recording pipeline."""
        pipeline.teardown(self, rec)

    def find(self, rid: str | None = None) -> Recording:
        """Find a recording."""
        return lifecycle.find(self, rid)

    def stop(self, rid: str | None = None, reason: str = "requested", by: object = None, watch: bool = False) -> Wire:  # noqa: FBT001, FBT002 - preserve legacy positional arguments
        """Stop a recording."""
        return lifecycle.stop(self, rid, reason, by, watch=watch)

    def stop_all(self, reason: str) -> None:
        """Stop all active recordings."""
        lifecycle.stop_all(self, reason)

    def status(self) -> Wire:
        """Return recording status."""
        return lifecycle.status(self)
