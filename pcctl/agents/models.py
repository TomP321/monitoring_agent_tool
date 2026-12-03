"""Agent tracking state models."""

import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Protocol


class State(StrEnum):
    """The state of an agent's current turn."""

    WORKING = "working"
    WAITING = "waiting"
    IDLE = "idle"
    UNKNOWN = "unknown"


STATES = tuple(state.value for state in State)
COUNTED = ("shell", "file", "desktop", "look", "other")
IDLE_NOTIFICATIONS = ("idle_prompt",)
STALE_CALL_S = 6 * 3600


def pid_from_key(key: str) -> int | None:
    """Read a process id from its agent key."""
    try:
        return int(str(key).rsplit(":", 1)[1])
    except (IndexError, ValueError):
        return None


type Wire = dict[str, Any]
type ProcessScan = Callable[..., Mapping[str, Mapping[str, Any]]]


@dataclass(frozen=True, slots=True)
class RunningCall:
    """A tool call that has not finished."""

    op: str
    text: str
    t: float


@dataclass(frozen=True, slots=True)
class CompletedCall:
    """The most recent completed tool call."""

    op: str | None
    text: str
    t: float
    err: bool


@dataclass(slots=True)
class AgentState:
    """State retained by the daemon for one agent."""

    key: str
    kind: str
    pid: int | None
    state_t: float
    first: float
    alive: bool = True
    parent: str | None = None
    cwd: str | None = None
    model: str | None = None
    session: str | None = None
    state: State = State.UNKNOWN
    started: float | None = None
    seen: float | None = None
    prompt: str | None = None
    turn_t: float | None = None
    running: dict[str, RunningCall] = field(default_factory=dict)
    last: CompletedCall | None = None
    waiting: str | None = None
    ended: float | None = None
    counts: dict[str, int] = field(default_factory=lambda: dict.fromkeys((*COUNTED, "errors"), 0))


class TrackerContext(Protocol):
    """Fields updated by tracker operations."""

    @property
    def scan(self) -> ProcessScan:
        """The process scanning callback."""
        ...

    @property
    def clock(self) -> Callable[[], float]:
        """The wall-clock callback."""
        ...

    hold_dead: float
    scan_every: float
    lock: threading.Lock
    agents: dict[str, AgentState]
    procs: Mapping[str, Mapping[str, Any]]
    scan_t: float
