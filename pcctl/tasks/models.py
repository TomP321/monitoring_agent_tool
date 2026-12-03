"""Task metadata types and wire records."""

import re
from dataclasses import dataclass
from typing import Any

type Wire = dict[str, Any]

ID_RE = re.compile(r"^t-[0-9]{8}-[0-9]{6}-[0-9a-f]{4}$")


class TaskError(Exception):
    """A task request that cannot be fulfilled."""


@dataclass(frozen=True, slots=True)
class Task:
    """The initial task metadata."""

    id: str
    agent: str
    model: str | None
    created: float
    session: str | None

    def wire(self) -> Wire:
        """Encode the legacy task metadata fields in order."""
        return {
            "id": self.id,
            "agent": self.agent,
            "model": self.model,
            "created": self.created,
            "session": self.session,
            "turns": [],
        }


@dataclass(frozen=True, slots=True)
class Turn:
    """Metadata for a turn started locally or by the launcher."""

    n: int
    message: str
    files_in: list[str]
    started: float
    pid: int | None = None
    worker: str | None = None
    exec: str | None = None
    pid_start: int | None = None

    def wire(self, *, remote: bool) -> Wire:
        """Encode the turn, retaining absent fields for the other execution mode."""
        row: Wire = {"n": self.n, "message": self.message, "files_in": self.files_in, "started": self.started}
        if remote:
            row.update(worker=self.worker, exec=self.exec)
        else:
            row["pid"] = self.pid
            row["pid_start"] = self.pid_start
        return row
