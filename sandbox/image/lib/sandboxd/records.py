"""Persistent record types and readers."""

from dataclasses import dataclass
from typing import cast

from .common import Document


@dataclass(frozen=True, slots=True)
class TaskState:
    """Persistent launcher task state."""

    document: Document
    starts: list[float] | None
    removed: float | None
    container: str | None
    key: str | None
    last_turn: int | None

    @classmethod
    def read(cls, doc: Document) -> "TaskState":
        """Read a record or file."""
        return cls(
            doc, doc.get("starts"), doc.get("removed"), doc.get("container"), doc.get("key"), doc.get("last_turn")
        )

    def with_key(self, key: str) -> "TaskState":
        """Return the record with its session key."""
        return self.read(self.document | {"key": key})

    def started(self, at: float, name: str) -> "TaskState":
        """Return the task state with a container start recorded."""
        doc = self.document.copy()
        doc["starts"].append(at)
        doc.pop("removed", None)
        doc["container"] = name
        return self.read(doc)

    def turn_started(self, n: int, exec_id: str, at: float) -> "TaskState":
        """Return the task state with a new turn recorded."""
        doc = self.document.copy()
        doc.setdefault("turns", {})[str(n)] = {"exec": exec_id, "started": at}
        doc["last_turn"] = n
        return self.read(doc)

    def turn_exec(self, n: int) -> str:
        """Find the execution identifier of a turn."""
        return cast(str, self.document["turns"][str(n)]["exec"])

    def stopped(self, at: float) -> "TaskState":
        """Return the task state with its removal recorded."""
        return self.read(self.document | {"removed": at})


@dataclass(frozen=True, slots=True)
class SessionRecord:
    """Persistent gateway session metadata."""

    id: str | None
    started: float | None
    last: float | None
    ended: float | None
    busy: int | None
    busy_since: float | None
    tools: dict[str, int] | None

    @classmethod
    def read(cls, doc: Document) -> "SessionRecord":
        """Read a record or file."""
        return cls(
            doc.get("id"),
            doc.get("started"),
            doc.get("last"),
            doc.get("ended"),
            doc.get("busy"),
            doc.get("busy_since"),
            doc.get("tools"),
        )


@dataclass(frozen=True, slots=True)
class UsageSample:
    """Resource usage recorded for one interval."""

    t: float
    dt: float
    cpus: float
    cpu_cores: float | None
    cpu_pct: float | None
    memory: Document
    io_r: int
    io_w: int
    net_rx: int
    net_tx: int
    pids: int
    top: list[Document]
    gpu: list[Document] | None
    home: int | None
    home_free: int | None

    def document(self) -> Document:
        """Convert the value to its wire document."""
        doc: Document = {"t": self.t, "dt": self.dt, "cpus": self.cpus}
        if self.cpu_cores is not None:
            doc.update(cpu_cores=self.cpu_cores, cpu_pct=self.cpu_pct)
        doc.update(self.memory)
        doc.update(io_r=self.io_r, io_w=self.io_w, net_rx=self.net_rx, net_tx=self.net_tx, pids=self.pids, top=self.top)
        if self.gpu:
            doc["gpu"] = self.gpu
        if self.home is not None:
            doc.update(home=self.home, home_free=self.home_free)
        return doc
