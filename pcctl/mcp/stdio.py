"""Stdio JSON-RPC transport and session state."""

import json
import os
import sys
import threading
from collections.abc import Mapping
from dataclasses import dataclass
from functools import partial
from typing import Any

from .. import __version__, agent
from ..client import Client, DaemonError, DaemonUnavailable
from . import actions, configuration, tools
from .definitions import DESKTOP_TOOLS, TOOLS
from .instructions import HEADLESS_INSTRUCTIONS, INSTRUCTIONS, for_client
from .models import DaemonConnection, Session, ToolError, View, Wire, rpc

PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")


@dataclass(init=False)
class Server:
    """State of one MCP session with the stdio transport by default."""

    cfg: Mapping[str, Any]
    client_name: str
    daemon: DaemonConnection
    views: dict[str, View]
    view_order: list[str]
    view_n: int
    out_lock: threading.Lock
    headless: bool
    environ: Mapping[str, str]

    def __init__(self, settings: configuration.McpConfiguration | None = None) -> None:
        settings = settings or configuration.read()
        self.cfg = settings.user
        self.client_name = f"mcp:{os.getpid()}"
        self.daemon = Client(self.client_name)
        self.daemon.agent = agent.detect(fallback="other")
        self.views = {}
        self.view_order = []
        self.view_n = 0
        self.out_lock = threading.Lock()
        self.headless = settings.headless
        self.environ = settings.environ

    def send(self, msg: Wire) -> None:
        """Write the response."""
        send(self, msg)

    def run(self) -> int:
        """Serve the stdio stream."""
        return run(self)

    def dispatch(self, msg: object) -> None:
        """Dispatch the request."""
        dispatch(self, msg)

    def call_tool(self, name: object, args: Wire) -> Wire:
        """Run a tool."""
        return call_tool(self, name, args)

    def tool_click(self, args: Wire) -> list[Wire]:
        """Run the click tool."""
        return actions.tool_click(self, args)

    def tool_move(self, args: Wire) -> list[Wire]:
        """Run the move tool."""
        return actions.tool_move(self, args)

    def tool_drag(self, args: Wire) -> list[Wire]:
        """Run the drag tool."""
        return actions.tool_drag(self, args)

    def tool_scroll(self, args: Wire) -> list[Wire]:
        """Run the scroll tool."""
        return actions.tool_scroll(self, args)

    def tool_type(self, args: Wire) -> list[Wire]:
        """Run the type tool."""
        return actions.tool_type(self, args)

    def tool_key(self, args: Wire) -> list[Wire]:
        """Run the key tool."""
        return actions.tool_key(self, args)

    def tool_actions(self, args: Wire) -> list[Wire]:
        """Run the actions tool."""
        return actions.tool_actions(self, args)

    def tool_screenshot(self, args: Wire) -> list[Wire]:
        """Run the screenshot tool."""
        return tools.tool_screenshot(self, args)

    def tool_clipboard(self, args: Wire) -> list[Wire]:
        """Run the clipboard tool."""
        return tools.tool_clipboard(self, args)

    def tool_windows(self, args: Wire) -> list[Wire]:
        """Run the windows tool."""
        return tools.tool_windows(self, args)

    def tool_record(self, args: Wire) -> list[Wire]:
        """Run the record tool."""
        return tools.tool_record(self, args)

    def tool_perf(self, args: Wire) -> list[Wire]:
        """Run the perf tool."""
        return tools.tool_perf(self, args)


def send(session: Server, msg: Wire) -> None:
    """Write a JSON-RPC response to stdout."""
    with session.out_lock:
        sys.stdout.write(json.dumps(msg, ensure_ascii=False) + "\n")
        sys.stdout.flush()


def run(session: Server) -> int:
    """Process the line-delimited JSON-RPC input stream."""
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            session.send({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}})
            continue
        for m in msg if isinstance(msg, list) else [msg]:
            session.dispatch(m)
    return 0


def dispatch(session: Session, msg: object) -> None:
    """Dispatch one JSON-RPC request without terminating on bad input."""
    if not isinstance(msg, dict) or "method" not in msg:
        return
    mid, method, params = msg.get("id"), msg["method"], msg.get("params") or {}
    if mid is None:
        return  # notification: nothing to answer
    try:
        if method == "initialize":
            want = params.get("protocolVersion")
            info = params.get("clientInfo") or {}
            if info.get("name"):
                session.client_name = f"mcp:{info['name']}:{os.getpid()}"
                session.daemon.name = session.client_name
                session.daemon.agent = agent.detect(hint=info["name"], fallback="other")
            result = {
                "protocolVersion": want if want in PROTOCOLS else PROTOCOLS[0],
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "pc", "title": "pcctl desktop control", "version": __version__},
                "instructions": HEADLESS_INSTRUCTIONS
                if session.headless
                else for_client(INSTRUCTIONS, session.cfg, session.environ),
            }
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            result = {
                "tools": [t for t in TOOLS if t["name"] not in DESKTOP_TOOLS]
                if session.headless
                else for_client(TOOLS, session.cfg, session.environ)
            }
        elif method == "tools/call":
            result = session.call_tool(params.get("name"), params.get("arguments") or {})
        elif method == "resources/list":
            result = {"resources": []}
        elif method == "resources/templates/list":
            result = {"resourceTemplates": []}
        elif method == "prompts/list":
            result = {"prompts": []}
        else:
            session.send(
                {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"method not found: {method}"}}
            )
            return
    except Exception as e:  # never let one request kill the server
        session.send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32603, "message": f"{type(e).__name__}: {e}"}})
        return
    session.send({"jsonrpc": "2.0", "id": mid, "result": result})


def call_tool(session: Session, name: object, args: Wire) -> Wire:
    """Dispatch a named tool and attach performance changes."""
    try:
        handler = getattr(session, "tool_" + str(name), None)
        if handler is None:
            desktop = getattr(actions, "tool_" + str(name), None) or getattr(tools, "tool_" + str(name), None)
            if desktop is not None:
                handler = partial(desktop, session)
        if session.headless and name in DESKTOP_TOOLS:
            raise ToolError(
                f"{name}: this machine has no desktop (headless), so there is nothing to see or "
                "drive; work in the shell"
            )
        if handler is None:
            raise ToolError(f"unknown tool {name!r}")
        content = handler(args)
        is_error = False
    except (ToolError, DaemonError, DaemonUnavailable) as e:
        content, is_error = [{"type": "text", "text": f"Error: {e}"}], True
    except (KeyError, TypeError, ValueError) as e:
        content, is_error = [{"type": "text", "text": f"Error: bad arguments ({type(e).__name__}: {e})"}], True
    if name != "perf":
        try:
            ch = rpc(session, "perf", kind="changes")
            if ch and ch.get("text"):
                content.append({"type": "text", "text": ch["text"]})
        except Exception:
            pass
    return {"content": content, "isError": is_error}


def main() -> int:
    """Serve the standard input and output transport."""
    return Server(configuration.read()).run()
