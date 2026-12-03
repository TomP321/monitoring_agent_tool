"""Worker record mirroring."""

import time
from dataclasses import dataclass
from pathlib import Path

from .agent_usage import AgentUsage, poll_agents
from .configuration import (
    MACHINE_ID,
    SOURCES,
)
from .context import Monitor, say
from .records import worker_state
from .tails import Tail, poll_tail
from .videos import Videos, poll_videos


@dataclass(init=False)
class Machine:
    """Mirroring state for a worker container."""

    monitor: Monitor
    tid: str
    home: Path
    store: Path
    tails: list[Tail]
    videos: Videos
    agents: AgentUsage
    quiet_since: float | None

    def __init__(self, monitor: Monitor, tid: str) -> None:
        self.monitor = monitor
        self.tid = tid
        self.home = Path(monitor.config.workers_src) / tid
        self.store = Path(monitor.config.workers_store) / tid
        self.store.mkdir(exist_ok=True, parents=True)
        self.tails = [Tail(self.monitor, name, self.home / rel, self.store) for name, rel in SOURCES.items()]
        self.videos = Videos(self.monitor, self.home, self.store, main=False)
        self.agents = AgentUsage(self.monitor, self.home, self.store)
        self.quiet_since: float | None = None


def poll_machine(state: Machine, n: int) -> None:
    """Mirror records for a worker machine."""
    for t in state.tails:
        poll_tail(t)
    if n % 3 == 0:
        poll_videos(state.videos)
    if n % 10 == 0:
        poll_agents(state.agents)


@dataclass(init=False)
class Workers:
    """The table of monitored workers."""

    monitor: Monitor
    machines: dict[str, Machine]

    def __init__(self, monitor: Monitor) -> None:
        self.monitor = monitor
        self.machines: dict[str, Machine] = {}


def poll_workers(state: Workers, n: int) -> None:
    """Update the worker table and mirror records."""
    if n % 5 == 1:
        try:
            names = [
                entry.name
                for entry in Path(state.monitor.config.workers_src).iterdir()
                if MACHINE_ID.fullmatch(entry.name)
            ]
        except OSError:
            names = []
        for tid in names:
            if tid not in state.machines:
                state.machines[tid] = Machine(state.monitor, tid)
    for tid, m in list(state.machines.items()):
        if m.quiet_since and time.time() - m.quiet_since > 600:
            continue
        try:
            poll_machine(m, n)
        except Exception as e:
            say(f"worker {tid}: {type(e).__name__}: {e}")
        if n % 30 == 0:
            removed = worker_state(state.monitor, tid).removed
            m.quiet_since = removed if removed and time.time() - removed > 120 else None
            if m.quiet_since:
                poll_machine(m, 30)
    if n % 30 == 0:
        active = [t for t, m in state.machines.items() if not m.quiet_since]
        with state.monitor.state_lock:
            state.monitor.status["task_containers"] = {"known": len(state.machines), "followed": active}
