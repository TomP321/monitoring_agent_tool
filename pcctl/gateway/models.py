"""Protocols for gateway tools and locked daemon state."""

import threading
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol

from ..client import Client
from ..mcp.models import DaemonConnection, Wire
from .configuration import GatewayConfiguration


@dataclass(init=False)
class LockedClient:
    """Serialize requests to one daemon connection."""

    connection: Client
    lock: threading.RLock

    def __init__(self, name: str | None = None, *, autostart: bool = True, timeout: float = 90.0) -> None:
        self.connection = Client(name, autostart=autostart, timeout=timeout)
        self.lock = threading.RLock()

    @property
    def name(self) -> str | None:
        """The label attached to requests."""
        return self.connection.name

    @name.setter
    def name(self, value: str | None) -> None:
        self.connection.name = value

    @property
    def agent(self) -> Mapping[str, object] | None:
        """The remote agent identity."""
        return self.connection.agent

    @agent.setter
    def agent(self, value: Mapping[str, object] | None) -> None:
        self.connection.agent = value

    def close(self) -> None:
        """Close the connection."""
        self.connection.close()

    def call(self, method: str, **params: object) -> object:
        """Send a request with the session lock held."""
        with self.lock:
            return self.connection.call(method, **params)


class ToolSession(Protocol):
    """Context needed by the remote tools."""

    settings: GatewayConfiguration
    client_label: str
    base_url: str
    daemon: DaemonConnection

    def report(
        self, op: str, detail: Wire, ms: float | None = None, err: object = None, cwd: str | None = None
    ) -> None:
        """Record a remote operation in the daemon journal."""
        ...

    def link(self, path: str) -> str:
        """Build the file URL for this client."""
        ...
