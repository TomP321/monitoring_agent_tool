"""MCP session view state and wire types."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol, cast

type Wire = dict[str, Any]
type Monitor = int | str | None
type Step = tuple[Wire, Monitor, str]


class ToolError(Exception):
    """A tool call with invalid or unavailable arguments."""


@dataclass(frozen=True, slots=True)
class View:
    """Coordinate mapping of one screenshot returned to a client."""

    id: str
    monitor: Monitor
    rx: float
    ry: float
    rw: float
    rh: float
    sx: float
    sy: float
    w: int
    h: int
    full: bool
    max_side: int | None


class DaemonConnection(Protocol):
    """The daemon connection used by either MCP transport."""

    name: str | None
    agent: Mapping[str, object] | None

    def call(self, method: str, **params: object) -> object:
        """Exchange a daemon request."""
        ...

    def close(self) -> None:
        """Close the connection."""
        ...


class Session(Protocol):
    """State shared by stdio and HTTP MCP sessions."""

    cfg: Mapping[str, Any]
    daemon: DaemonConnection
    views: dict[str, View]
    view_order: list[str]
    view_n: int
    client_name: str
    headless: bool
    environ: Mapping[str, str]

    def send(self, msg: Wire) -> None:
        """Send one response through the session transport."""
        ...

    def call_tool(self, name: object, args: Wire) -> Wire:
        """Call a tool and return its content."""
        ...


def rpc(session: Session, method: str, **params: object) -> Wire:
    """Decode the object returned by a daemon request."""
    return cast(Wire, session.daemon.call(method, **params))
