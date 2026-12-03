"""Compatibility tracker state and constructor."""

import threading
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from .. import agent as agent_mod
from .models import AgentState, ProcessScan, Wire
from .operations import about, apply, begin, finish, seed, snapshot


@dataclass(init=False, slots=True)
class Tracker:
    """Live state of the daemon's agent tracker."""

    scan: ProcessScan
    clock: Callable[[], float]
    hold_dead: float
    scan_every: float
    lock: threading.Lock
    agents: dict[str, AgentState]
    procs: Mapping[str, Mapping[str, Any]]
    scan_t: float

    def __init__(
        self,
        scan: ProcessScan | None = None,
        clock: Callable[[], float] = time.time,
        hold_dead: float = 120.0,
        scan_every: float = 2.0,
    ) -> None:
        self.scan = scan or agent_mod.scan
        self.clock, self.hold_dead, self.scan_every = clock, hold_dead, scan_every
        self.lock = threading.Lock()
        self.agents = {}
        self.procs, self.scan_t = {}, 0.0

    def apply(self, e: Wire) -> None:
        """Take note of one journal entry. Entries without an agent (manual commands) are not tracked."""
        apply(self, e)

    def about(self, who: Wire | None, model: str | None = None, session: str | None = None) -> None:
        """What a hook says about its agent besides the event itself."""
        about(self, who, model, session)

    def begin(
        self,
        who: Wire | None,
        op: str,
        text: str,
        session: str | None = None,
        cwd: str | None = None,
        call: object = None,
        t: float | None = None,
    ) -> None:
        """Record the start of a tool call."""
        begin(self, who, op, text, session, cwd, call, t)

    def finish(self, who: Wire | None, call: object = None, t: float | None = None) -> None:
        """A tool call ended (its journal entry, if any, comes right after). Without an id: all of them."""
        finish(self, who, call, t)

    def seed(self, entries: Iterable[Wire]) -> None:
        """Rebuild the state from recent journal entries (daemon start): then `snapshot` drops what is gone."""
        seed(self, entries)

    def snapshot(self, desktop: Iterable[str] = ()) -> Wire:
        """Return the historical live snapshot record."""
        return snapshot(self, desktop)
