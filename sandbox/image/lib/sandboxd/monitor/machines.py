import time
from pathlib import Path

from .agent_usage import AgentUsage
from .config import (
    MACHINE_ID,
    SOURCES,
)
from .context import say
from .tails import Tail
from .usage import Reports
from .videos import Videos


class Machine:
    """The records of one task's container: the same copies as for the sandbox, in workers/<task id>/."""

    def __init__(self, monitor: Reports, tid: str) -> None:
        self.monitor = monitor
        self.tid = tid
        self.home = Path(monitor.config.workers_src) / tid
        self.store = Path(monitor.config.workers_store) / tid
        self.store.mkdir(exist_ok=True, parents=True)
        self.tails = [Tail(self.monitor, name, self.home / rel, self.store) for name, rel in SOURCES.items()]
        self.videos = Videos(self.monitor, self.home, self.store, main=False)
        self.agents = AgentUsage(self.monitor, self.home, self.store)
        self.quiet_since: float | None = None

    def poll(self, n: int) -> None:
        for t in self.tails:
            t.poll()
        if n % 3 == 0:
            self.videos.poll()
        if n % 10 == 0:
            self.agents.poll()


class Workers:
    """Every task's container, found in the workers volume. A container removed a while ago is read one last
    time and then left alone (its home stays, nothing writes to it any more)."""

    def __init__(self, monitor: Reports) -> None:
        self.monitor = monitor
        self.machines: dict[str, Machine] = {}

    def poll(self, n: int) -> None:
        if n % 5 == 1:
            try:
                names = [
                    entry.name
                    for entry in Path(self.monitor.config.workers_src).iterdir()
                    if MACHINE_ID.fullmatch(entry.name)
                ]
            except OSError:
                names = []
            for tid in names:
                if tid not in self.machines:
                    self.machines[tid] = Machine(self.monitor, tid)
        for tid, m in list(self.machines.items()):
            if m.quiet_since and time.time() - m.quiet_since > 600:
                continue  # removed long ago: everything was copied
            try:
                m.poll(n)
            except Exception as e:
                say(f"worker {tid}: {type(e).__name__}: {e}")
            if n % 30 == 0:
                removed = self.monitor.worker_state(tid).removed
                m.quiet_since = removed if removed and time.time() - removed > 120 else None
                if m.quiet_since:  # one last full pass before leaving it alone
                    m.poll(30)
        if n % 30 == 0:
            active = [t for t, m in self.machines.items() if not m.quiet_since]
            with self.monitor.state_lock:
                self.monitor.status["task_containers"] = {"known": len(self.machines), "followed": active}
