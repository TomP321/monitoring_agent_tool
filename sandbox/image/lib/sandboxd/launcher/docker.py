"""Docker Engine API over its Unix socket."""

import http.client
import json
import socket
from typing import Protocol

from ..common import Document


class DockerError(Exception):
    """A Docker API failure."""

    def __init__(self, status: int, msg: object) -> None:
        super().__init__(f"Docker {status}: {msg}")
        self.status = status


class UnixConnection(http.client.HTTPConnection):
    """HTTP transport over a Unix socket."""

    def __init__(self, path: str, timeout: float = 60) -> None:
        super().__init__("localhost", timeout=timeout)
        self.path = path

    def connect(self) -> None:
        """Connect the HTTP transport to the Unix socket."""
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.path)


class DockerAPI(Protocol):
    """The Docker request interface."""

    def __call__(
        self,
        method: str,
        path: str,
        body: Document | None = None,
        timeout: float = 60,
        ok: tuple[int, ...] = (200, 201, 204, 304),
        *,
        raw: bool = False,
    ) -> object:
        """Send a Docker API request."""
        ...


class DockerClient:
    """Client for the Docker Engine API."""

    def __init__(self, socket_path: str) -> None:
        self.socket_path = socket_path

    def __call__(
        self,
        method: str,
        path: str,
        body: Document | None = None,
        timeout: float = 60,
        ok: tuple[int, ...] = (200, 201, 204, 304),
        *,
        raw: bool = False,
    ) -> object:
        """Send a Docker API request."""
        conn = UnixConnection(self.socket_path, timeout)

        try:
            payload_bytes = json.dumps(body).encode() if body is not None else None
            conn.request(
                method, "/v1.45" + path, payload_bytes, {"Content-Type": "application/json"} if payload_bytes else {}
            )
            r = conn.getresponse()
            payload = r.read()
        finally:
            conn.close()
        if r.status not in ok:
            try:
                msg = json.loads(payload).get("message")
            except ValueError:
                msg = payload.decode("utf-8", "replace")[:300]
            raise DockerError(r.status, msg)
        if raw:
            return payload
        return json.loads(payload) if payload.strip() else None
