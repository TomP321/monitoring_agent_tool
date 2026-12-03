"""HTTP and MCP test client state and requests."""

from __future__ import annotations

import contextlib
import json
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

if TYPE_CHECKING:
    from ssl import SSLContext


@dataclass(init=False)
class Remote:
    """Connection settings of a test client."""

    base: str
    key: str
    ctx: SSLContext

    def __init__(self, base: str, key: str, cafile: str | Path | None = None) -> None:
        import ssl

        self.base, self.key = base.rstrip("/"), key
        self.ctx = ssl.create_default_context(cafile=cafile)


def remote_get(state: Remote, path: str, *, key: bool = True, timeout: float = 30) -> tuple[int, str]:
    """Request a path.

    Returns:
        HTTP status and body, or zero and the connection error.
    """
    req = urllib.request.Request(state.base + path, headers={"Authorization": "Bearer " + state.key} if key else {})
    try:
        with urllib.request.urlopen(req, context=state.ctx, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")
    except OSError as e:
        return 0, str(getattr(e, "reason", e))


def open_session(state: Remote) -> McpSession:
    """Create an MCP session value."""
    return McpSession(state)


@dataclass(init=False)
class McpSession:
    """The current MCP session and request counter."""

    remote: Remote
    id: str | None
    n: int

    def __init__(self, remote: Remote) -> None:
        self.remote = remote
        self.id: str | None = None
        self.n = 0


def post(
    state: McpSession, method: str, params: dict[str, Any] | None = None, *, notify: bool = False, timeout: float = 120
) -> dict[str, Any] | None:
    """Send an MCP JSON-RPC message."""
    msg: dict[str, Any] = {"jsonrpc": "2.0", "method": method, "params": params or {}}
    if not notify:
        state.n += 1
        msg["id"] = state.n
    h = {
        "Authorization": "Bearer " + state.remote.key,
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "MCP-Protocol-Version": "2025-06-18",
    }
    if state.id:
        h["Mcp-Session-Id"] = state.id
    req = urllib.request.Request(state.remote.base + "/mcp", json.dumps(msg).encode(), h)
    with urllib.request.urlopen(req, context=state.remote.ctx, timeout=timeout) as r:
        state.id = r.headers.get("Mcp-Session-Id") or state.id
        body = r.read().decode("utf-8", "replace")
    if notify or not body.strip():
        return None
    if body.lstrip().startswith(("data:", "event:")):
        body = [line[5:] for line in body.splitlines() if line.startswith("data:")][-1]
    doc = json.loads(body)
    if "error" in doc:
        raise RuntimeError(doc["error"].get("message") or str(doc["error"]))
    return cast("dict[str, Any] | None", doc.get("result"))


def start_session(state: McpSession) -> dict[str, Any]:
    """Start the session."""
    handshake = post(
        state,
        "initialize",
        {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "sandboxctl-test", "version": "1"},
        },
    )
    post(state, "notifications/initialized", notify=True)
    return cast(dict[str, Any], handshake)


def close_session(state: McpSession) -> None:
    """End an MCP session."""
    if not state.id:
        return
    req = urllib.request.Request(
        state.remote.base + "/mcp",
        method="DELETE",
        headers={"Authorization": "Bearer " + state.remote.key, "Mcp-Session-Id": state.id},
    )
    with contextlib.suppress(OSError):
        urllib.request.urlopen(req, context=state.remote.ctx, timeout=30).close()


def call_tool(state: McpSession, name: str, timeout: float = 120, **args: object) -> tuple[str, int, bool]:
    """Call an MCP tool and extract its result.

    Returns:
        Concatenated text, image count and whether the tool reported an error.
    """
    r = cast(dict[str, Any], post(state, "tools/call", {"name": name, "arguments": args}, timeout=timeout))
    text = "".join(c.get("text", "") for c in r.get("content", []) if c.get("type") == "text")
    return text, sum(1 for c in r.get("content", []) if c.get("type") == "image"), bool(r.get("isError"))
