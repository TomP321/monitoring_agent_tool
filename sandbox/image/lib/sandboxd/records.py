"""Internal views of the launcher's and gateway's persistent records.

The raw task document is retained for writes: fields from older versions (including
unknown fields and absent optional fields) must not be lost or moved.
"""

from dataclasses import dataclass
from typing import cast

from .common import Document


@dataclass(frozen=True, slots=True)
class TaskState:
    document: Document
    starts: list[float] | None
    removed: float | None
    container: str | None
    key: str | None
    last_turn: int | None

    @classmethod
    def read(cls, doc: Document) -> "TaskState":
        return cls(
            doc, doc.get("starts"), doc.get("removed"), doc.get("container"), doc.get("key"), doc.get("last_turn")
        )

    def with_key(self, key: str) -> "TaskState":
        return self.read(self.document | {"key": key})

    def started(self, at: float, name: str) -> "TaskState":
        doc = self.document.copy()
        doc["starts"].append(at)
        doc.pop("removed", None)
        doc["container"] = name
        return self.read(doc)

    def turn_started(self, n: int, exec_id: str, at: float) -> "TaskState":
        doc = self.document.copy()
        doc.setdefault("turns", {})[str(n)] = {"exec": exec_id, "started": at}
        doc["last_turn"] = n
        return self.read(doc)

    def turn_exec(self, n: int) -> str:
        return cast(str, self.document["turns"][str(n)]["exec"])

    def stopped(self, at: float) -> "TaskState":
        return self.read(self.document | {"removed": at})


@dataclass(frozen=True, slots=True)
class SessionRecord:
    id: str | None
    started: float | None
    last: float | None
    ended: float | None
    busy: int | None
    busy_since: float | None
    tools: dict[str, int] | None

    @classmethod
    def read(cls, doc: Document) -> "SessionRecord":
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
