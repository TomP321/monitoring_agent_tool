"""Typed records and states."""

from dataclasses import dataclass
from enum import StrEnum

from ..common import Document


class AgentKind(StrEnum):
    """Agent kind values."""

    CLAUDE = "claude"
    CODEX = "codex"


@dataclass(frozen=True, slots=True)
class TokenRecord:
    """Token use from one model request."""

    t: float
    agent: AgentKind
    session: str | None
    model: str | None
    input: int
    cache_read: int
    cache_write_5m: int
    cache_write_1h: int
    output: int
    file: str
    reasoning: int | None = None
    limits: Document | None = None

    def document(self) -> Document:
        """Convert the value to its wire document."""
        doc: Document = {
            "t": self.t,
            "agent": self.agent,
            "session": self.session,
            "model": self.model,
            "input": self.input,
            "cache_read": self.cache_read,
            "cache_write_5m": self.cache_write_5m,
            "cache_write_1h": self.cache_write_1h,
            "output": self.output,
        }
        if self.reasoning is not None:
            doc["reasoning"] = self.reasoning
        doc["file"] = self.file
        if self.limits:
            doc["limits"] = self.limits
        return doc


@dataclass(frozen=True, slots=True)
class LimitReading:
    """A subscription limit observation."""

    t: float
    agent: str
    windows: Document

    def document(self) -> Document:
        """Convert the value to its wire document."""
        return {"t": self.t, "agent": self.agent, **self.windows}


class VideoState(StrEnum):
    """Video state values."""

    NONE = "none"
    PENDING = "pending"
    DONE = "done"
