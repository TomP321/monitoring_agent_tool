"""The fields of a Docker container listing used by the launcher."""

from dataclasses import dataclass
from typing import cast

from ..common import Document


@dataclass(frozen=True, slots=True)
class Worker:
    task: str | None
    state: str | None
    status: str | None
    document: Document

    @classmethod
    def read(cls, doc: Document) -> "Worker":
        return cls(doc["Labels"].get("sandbox.worker.task"), doc.get("State"), doc.get("Status"), doc)

    @property
    def name(self) -> str:
        return cast(str, self.document["Names"][0])
