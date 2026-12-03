"""Typed records and states."""

from dataclasses import dataclass
from typing import cast

from ..common import Document


@dataclass(frozen=True, slots=True)
class Worker:
    """A Docker worker listing."""

    task: str | None
    state: str | None
    status: str | None
    document: Document

    @classmethod
    def read(cls, doc: Document) -> "Worker":
        """Read a record or file."""
        return cls(doc["Labels"].get("sandbox.worker.task"), doc.get("State"), doc.get("Status"), doc)

    @property
    def name(self) -> str:
        """Return the container name."""
        return cast(str, self.document["Names"][0])
