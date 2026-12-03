from __future__ import annotations

import contextlib
import json
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, cast


class Remote:
    """A sandbox as a client elsewhere sees it: HTTPS, an API key, MCP on /mcp."""

    def __init__(self, base: str, key: str, cafile: str | Path | None = None) -> None:
        import ssl

        self.base, self.key = base.rstrip("/"), key
        self.ctx = ssl.create_default_context(cafile=cafile)

    def get(self, path: str, key: bool = True, timeout: float = 30) -> tuple[int, str]:
        """(HTTP status, body); status 0 with the reason when the server is not reached."""
        req = urllib.request.Request(self.base + path, headers={"Authorization": "Bearer " + self.key} if key else {})
        try:
            with urllib.request.urlopen(req, context=self.ctx, timeout=timeout) as r:
                return r.status, r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8", "replace")
        except OSError as e:
            return 0, str(getattr(e, "reason", e))

    def session(self) -> McpSession:
        return McpSession(self)


class McpSession:
    def __init__(self, remote: Remote) -> None:
        self.remote = remote
        self.id: str | None = None
        self.n = 0

    def post(
        self, method: str, params: dict[str, Any] | None = None, notify: bool = False, timeout: float = 120
    ) -> dict[str, Any] | None:
        msg: dict[str, Any] = {"jsonrpc": "2.0", "method": method, "params": params or {}}
        if not notify:
            self.n += 1
            msg["id"] = self.n
        h = {
            "Authorization": "Bearer " + self.remote.key,
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": "2025-06-18",
        }
        if self.id:
            h["Mcp-Session-Id"] = self.id
        req = urllib.request.Request(self.remote.base + "/mcp", json.dumps(msg).encode(), h)
        with urllib.request.urlopen(req, context=self.remote.ctx, timeout=timeout) as r:
            self.id = r.headers.get("Mcp-Session-Id") or self.id
            body = r.read().decode("utf-8", "replace")
        if notify or not body.strip():
            return None
        if body.lstrip().startswith(("data:", "event:")):  # an event stream: the last message
            body = [line[5:] for line in body.splitlines() if line.startswith("data:")][-1]
        doc = json.loads(body)
        if "error" in doc:
            raise RuntimeError(doc["error"].get("message") or str(doc["error"]))
        return cast("dict[str, Any] | None", doc.get("result"))

    def start(self) -> dict[str, Any]:
        info = self.post(
            "initialize",
            {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "sandboxctl-test", "version": "1"},
            },
        )
        self.post("notifications/initialized", notify=True)
        return cast(dict[str, Any], info)

    def close(self) -> None:
        """End the session: the sandbox removes its container instead of keeping it until it has been idle."""
        if not self.id:
            return
        req = urllib.request.Request(
            self.remote.base + "/mcp",
            method="DELETE",
            headers={"Authorization": "Bearer " + self.remote.key, "Mcp-Session-Id": self.id},
        )
        with contextlib.suppress(OSError):
            urllib.request.urlopen(req, context=self.remote.ctx, timeout=30).close()

    def tool(self, name: str, timeout: float = 120, **args: object) -> tuple[str, int, bool]:
        """(text, number of images, True when the tool reported an error)"""
        r = cast(dict[str, Any], self.post("tools/call", {"name": name, "arguments": args}, timeout=timeout))
        text = "".join(c.get("text", "") for c in r.get("content", []) if c.get("type") == "text")
        return text, sum(1 for c in r.get("content", []) if c.get("type") == "image"), bool(r.get("isError"))
