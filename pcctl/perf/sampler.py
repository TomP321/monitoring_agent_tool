"""Sampler state and compatibility entry points."""

import threading
import time
from collections import OrderedDict, deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from . import sampling
from .common import DEFAULT_THRESHOLDS, Metrics, Rules, Sides, Wire
from .reader import LinuxReader
from .thresholds import levels


@dataclass(init=False)
class PerfSampler:
    """Live sampler state with per-client baselines."""

    interval: float
    history_seconds: int
    thresholds: Wire
    reader: Callable[[], Wire]
    clock: Callable[[], float]
    lock: threading.RLock
    thread_lock: threading.Lock
    stop_event: threading.Event
    thread: threading.Thread | None
    latest: Wire | None
    smooth_window: deque[tuple[float, Metrics]]
    history_rows: deque[tuple[float, tuple[float | None, ...]]]
    baselines: OrderedDict[str, tuple[float, Metrics, Sides]]
    event_window: deque[tuple[float, Metrics]]
    event_values: Metrics
    event_sides: Sides
    active_deltas: dict[str, int]
    event_rows: deque[Wire]
    event_id: int
    rules: Rules
    current: Metrics
    vram_leaders: dict[int, Wire]

    def __init__(
        self,
        interval: float = 2.0,
        history_seconds: int = 1800,
        proc_interval: float = 4.0,
        thresholds: Mapping[str, Any] | None = None,
        *,
        reader: Callable[[], Wire] | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        if interval <= 0 or history_seconds < 0 or proc_interval < 0:
            raise ValueError("interval must be positive and retention and process interval nonnegative")
        self.interval = float(interval)
        self.history_seconds = history_seconds
        self.thresholds = {**DEFAULT_THRESHOLDS, **(thresholds or {})}
        for key in ("ram_pct", "vram_pct", "cpu_pct", "temp_c", "nvme_temp_c"):
            self.thresholds[key] = levels(self.thresholds[key])
        self.reader = LinuxReader(proc_interval) if reader is None else reader
        self.clock = time.monotonic if clock is None else clock

        self.lock = threading.RLock()
        self.thread_lock = threading.Lock()
        self.stop_event = threading.Event()
        self.thread = None
        self.latest = None
        self.smooth_window = deque()
        self.history_rows = deque()
        self.baselines = OrderedDict()
        self.event_window = deque()
        self.event_values = {}
        self.event_sides = {}
        self.active_deltas = {}
        self.event_rows = deque(maxlen=200)
        self.event_id = 0

    def start(self) -> None:
        """Start the sampler thread if it is not running."""
        sampling.start(self)

    def stop(self) -> None:
        """Stop and join the sampler thread."""
        sampling.stop(self)

    def sample_now(self) -> Wire:
        """Sample immediately and return a copied snapshot."""
        return sampling.sample_now(self)

    def snapshot(self, top: int = 5) -> Wire:
        """Return a copied snapshot limited to the requested processes."""
        return sampling.snapshot(self, top)

    def history(self, seconds: int = 300, points: int = 60) -> Wire:
        """Return history points within the requested interval."""
        return sampling.history(self, seconds, points)

    def changes(self, client: str, peek: bool = False, force: bool = False) -> Wire | None:  # noqa: FBT001, FBT002 - preserve legacy positional arguments
        """Report substantial changes since the client baseline."""
        return sampling.changes(self, client, peek=peek, force=force)

    def events(self, since_id: int = 0, limit: int = 50) -> list[Wire]:
        """Return the bounded event sequence after the requested ID."""
        return sampling.events(self, since_id, limit)
