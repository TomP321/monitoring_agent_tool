"""Session container requests and forwarding."""

import json
import threading
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import cast

from ..mcp.models import Wire
from .configuration import FORWARD_TIMEOUT

type Forwarded = tuple[str, str]


class RemoteGone(Exception):
    """The session's container cannot be reached (removed, restarting): ask the launcher again."""


@dataclass(init=False, slots=True)
class Remote:
    """The container of one MCP session: the same gateway runs there, reached with that container's key."""

    url: str
    key: str
    prefix: str
    container: str | None
    msid: str | None
    n: int
    lock: threading.Lock

    def __init__(self, info: Wire, prefix: str) -> None:
        self.url, self.key, self.prefix = info["url"].rstrip("/"), info["key"], prefix
        self.container = info.get("container")
        self.msid = None
        self.n = 0
        self.lock = threading.Lock()

    def headers(self, fwd: Forwarded | None) -> dict[str, str]:
        """Build the forwarded MCP request headers."""
        return headers(self, fwd)

    def post(self, msg: Wire, fwd: Forwarded | None, timeout: float = FORWARD_TIMEOUT) -> object:
        """Send an MCP request to the session container."""
        return post(self, msg, fwd, timeout)

    def call(self, name: object, args: Wire, client_info: Wire, fwd: Forwarded | None) -> Wire:
        """Initialize the container session and forward one call."""
        return call(self, name, args, client_info, fwd)

    def fetch(self, path: str) -> bytes:
        """A file of the container, as bytes (for the session's record of a video it made)."""
        return fetch(self, path)


def headers(remote: Remote, fwd: Forwarded | None) -> dict[str, str]:
    """Build the forwarded MCP request headers."""
    h = {
        "Authorization": "Bearer " + remote.key,
        "Content-Type": "application/json",
        "Accept": "application/json",
        "MCP-Protocol-Version": "2025-06-18",
        "X-Forwarded-Prefix": remote.prefix,
    }
    if fwd and fwd[1]:
        h["X-Forwarded-Proto"], h["X-Forwarded-Host"] = fwd[0] or "http", fwd[1]
    if remote.msid:
        h["Mcp-Session-Id"] = remote.msid
    return h


def post(remote: Remote, msg: Wire, fwd: Forwarded | None, timeout: float = FORWARD_TIMEOUT) -> object:
    """Send an MCP request to the session container."""
    req = urllib.request.Request(remote.url + "/mcp", json.dumps(msg).encode(), remote.headers(fwd), method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            remote.msid = r.headers.get("Mcp-Session-Id") or remote.msid
            body = r.read()
    except urllib.error.HTTPError as e:
        if e.code == 404:  # its gateway restarted and forgot the session
            remote.msid = None
        raise RemoteGone(f"HTTP {e.code}") from None
    except (OSError, ValueError) as e:
        raise RemoteGone(str(e)) from None
    return json.loads(body) if body.strip() else None


def call(remote: Remote, name: object, args: Wire, client_info: Wire, fwd: Forwarded | None) -> Wire:
    """Initialize the container session and forward one call."""
    with remote.lock:
        remote.n += 1
        if remote.msid is None:
            remote.post(
                {
                    "jsonrpc": "2.0",
                    "id": f"init-{remote.n}",
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2025-06-18",
                        "capabilities": {},
                        "clientInfo": client_info or {"name": "pcctl-gateway"},
                    },
                },
                fwd,
                timeout=60,
            )
            remote.post({"jsonrpc": "2.0", "method": "notifications/initialized"}, fwd, timeout=60)
        n = remote.n
    reply = remote.post(
        {"jsonrpc": "2.0", "id": n, "method": "tools/call", "params": {"name": name, "arguments": args}}, fwd
    )
    if not isinstance(reply, dict) or "result" not in reply:
        err = (reply or {}).get("error") if isinstance(reply, dict) else None
        return {
            "content": [{"type": "text", "text": f"Error: {(err or {}).get('message') or 'no answer'}"}],
            "isError": True,
        }
    return cast(Wire, reply["result"])


def fetch(remote: Remote, path: str) -> bytes:
    """A file of the container, as bytes (for the session's record of a video it made)."""
    from urllib.parse import quote

    req = urllib.request.Request(
        remote.url + "/files/root" + quote(path), headers={"Authorization": "Bearer " + remote.key}
    )
    with urllib.request.urlopen(req, timeout=600) as r:
        return cast(bytes, r.read())
