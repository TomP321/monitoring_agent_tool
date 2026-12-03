"""One remote MCP session and its lifecycle."""

import contextlib
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from typing import Any, cast

from .. import agent, sessionlog, tasks
from .. import configuration as config
from ..client import DaemonError, DaemonUnavailable
from ..mcp import Server
from ..mcp.models import DaemonConnection, View, Wire
from ..mcp.stdio import call_tool, dispatch
from . import configuration, files_tool, shell_tool, task_tools
from .configuration import LOCAL_TOOLS
from .definitions import REMOTE_INSTRUCTIONS, REMOTE_INSTRUCTIONS_HEADLESS, REMOTE_NAMES, REMOTE_TOOLS
from .models import LockedClient
from .paths import url_path
from .remote import Forwarded, Remote, RemoteGone


def quiet[**P, T](fn: Callable[P, T], *args: P.args, **kwargs: P.kwargs) -> T | None:
    """Ignore errors during best-effort session shutdown."""
    try:
        return fn(*args, **kwargs)
    except Exception:
        return None


@dataclass(init=False)
class RemoteServer:
    """One MCP session of a remote client."""

    settings: configuration.GatewayConfiguration
    sid: str
    key_name: str
    peer: str
    cfg: Mapping[str, Any]
    client_name: str
    daemon: DaemonConnection
    views: dict[str, View]
    view_order: list[str]
    view_n: int
    headless: bool
    environ: Mapping[str, str]
    log: sessionlog.SessionLog
    who: dict[str, object]
    client_label: str
    lock: threading.Lock
    used: float
    reply: Wire | None
    base_url: str
    fwd: Forwarded | None
    client_info: Wire
    remote: Remote | None
    containers: bool
    remote_lock: threading.Lock

    def __init__(
        self, sid: str, key_name: str, peer: str, *, settings: configuration.GatewayConfiguration | None = None
    ) -> None:
        self.settings = settings or configuration.read()
        desktop = Server(replace(self.settings.mcp, user=config.load()))
        self.cfg = desktop.cfg
        self.client_name = desktop.client_name
        self.views = desktop.views
        self.view_order = desktop.view_order
        self.view_n = desktop.view_n
        self.headless = desktop.headless
        self.environ = desktop.environ
        self.sid, self.key_name, self.peer = sid, key_name, peer
        self.log = sessionlog.SessionLog(
            None if sid.startswith("anon-") else sid, key_name, peer, root=self.settings.sessions_dir
        )
        self.daemon = LockedClient(self.client_name)
        self.who = {"kind": "other", "key": f"other:remote-{self.log.id[:8]}"}
        self.daemon.agent = self.who
        self.client_label = f"remote:{key_name}@{peer}"
        self.daemon.name = self.client_label
        self.lock = threading.Lock()
        self.used = time.monotonic()
        self.reply = None
        self.base_url = ""
        self.fwd = None
        self.client_info = {}
        self.remote = None
        self.containers = False
        self.remote_lock = threading.Lock()

    def send(self, msg: Wire) -> None:
        """Retain the response for the HTTP transport."""
        self.reply = msg

    def handle(self, msg: object) -> Wire | None:
        """The answer to one JSON-RPC message, or None for a notification."""
        return handle(self, msg)

    def call_tool(self, name: object, args: Wire) -> Wire:
        """Every tool call, desktop or remote, goes into the session's record (sessionlog)."""
        return handle_tool(self, name, args)

    def container(self) -> Remote:
        """The session's own container, started (or started again) by the launcher."""
        return get_container(self)

    def forward(self, name: object, args: Wire) -> Wire:
        """Forward a call, replacing a vanished container once."""
        return forward(self, name, args)

    def end(self) -> None:
        """The client closed the session: its container can go."""
        end(self)

    def report(
        self, op: str, detail: Wire, ms: float | None = None, err: object = None, cwd: str | None = None
    ) -> None:
        """Remote clients have no hooks: what they do outside the desktop is reported here, in the same form."""
        report(self, op, detail, ms, err, cwd)

    def link(self, path: str) -> str:
        """Where a client downloads a file of this machine (with its API key)."""
        return link(self, path)

    def tool_shell(self, args: Wire) -> list[Wire]:
        """Dispatch the remote shell tool."""
        return shell_tool.tool_shell(self, args)

    def tool_files(self, args: Wire) -> list[Wire]:
        """Dispatch the remote files tool."""
        return files_tool.tool_files(self, args)

    def tool_task(self, args: Wire) -> list[Wire]:
        """Dispatch the remote task tool."""
        return task_tools.tool_task(self, args)

    def tool_log(self, args: Wire) -> list[Wire]:
        """Dispatch the remote log tool."""
        return task_tools.tool_log(self, args)

    def tool_agents(self, args: Wire) -> list[Wire]:
        """Dispatch the remote agents tool."""
        return task_tools.tool_agents(self, args)


def handle(session: RemoteServer, msg: object) -> Wire | None:
    """The answer to one JSON-RPC message, or None for a notification."""
    session.used = time.monotonic()
    if not isinstance(msg, dict) or "method" not in msg or msg.get("id") is None:
        return None
    method, params = msg["method"], msg.get("params")
    if params is None:
        params = {}
    if not isinstance(params, dict) or (
        method == "tools/call"
        and (not isinstance(params.get("name"), str) or not isinstance(params.get("arguments", {}), dict))
    ):
        return {"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32602, "message": "invalid params"}}
    if method == "tools/call" and params.get("name") in REMOTE_NAMES:
        return {
            "jsonrpc": "2.0",
            "id": msg["id"],  # may run for long: not under the views lock
            "result": session.call_tool(params.get("name"), params.get("arguments") or {}),
        }
    with session.lock:
        session.reply = None
        dispatch(session, msg)
        reply = cast(Wire | None, session.reply)
    if reply and method == "initialize" and "result" in reply:
        info = params.get("clientInfo") or {}
        session.client_info = info if isinstance(info, dict) else {}
        kind = agent.from_name(info.get("name")) or "other"
        session.who = {"kind": kind, "key": f"{kind}:remote-{session.log.id[:8]}"}
        session.log.client(info)
        session.daemon.agent = session.who
        session.client_label = f"remote:{info.get('name') or '?'}:{session.key_name}@{session.peer}"
        session.daemon.name = session.client_name = session.client_label
        reply["result"]["instructions"] = REMOTE_INSTRUCTIONS_HEADLESS if session.headless else REMOTE_INSTRUCTIONS
        reply["result"]["serverInfo"]["title"] = "pcctl remote machine"
    elif reply and method == "tools/list" and "result" in reply:
        reply["result"]["tools"] = reply["result"]["tools"] + REMOTE_TOOLS
    return reply


def handle_tool(session: RemoteServer, name: object, args: Wire) -> Wire:
    """Every tool call, desktop or remote, goes into the session's record (sessionlog)."""
    t0 = time.monotonic()
    session.log.begin(name)
    try:
        if session.containers and session.settings.tasks.launcher_url and name not in LOCAL_TOOLS:
            result = session.forward(name, args)
        else:
            result = call_tool(session, name, args)
    except Exception:
        session.log.finish()
        raise
    session.log.call(name, args, result, (time.monotonic() - t0) * 1000)
    return result


def get_container(session: RemoteServer) -> Remote:
    """The session's own container, started (or started again) by the launcher."""
    with session.remote_lock:
        if session.remote is None:
            info = tasks.launcher(
                "POST", "/session", {"session": session.log.id}, timeout=300, settings=session.settings.tasks
            )
            session.remote = Remote(info, f"/s/{session.log.id}")
            session.log.fetch = session.remote.fetch
        return session.remote


def forward(session: RemoteServer, name: object, args: Wire) -> Wire:
    """Forward a call, replacing a vanished container once."""
    for attempt in (1, 2):
        try:
            remote = session.container()
            return remote.call(name, args, session.client_info, session.fwd)
        except tasks.TaskError as e:
            return {
                "content": [{"type": "text", "text": f"Error: no machine for this session: {e}"}],
                "isError": True,
            }
        except RemoteGone as e:
            with session.remote_lock:
                session.remote = None  # removed while idle, or restarting: the launcher brings it back
            if attempt == 2:
                return {
                    "content": [
                        {"type": "text", "text": f"Error: this session's machine does not answer ({e}); try again"}
                    ],
                    "isError": True,
                }
    raise AssertionError("unreachable forwarding attempt")


def end(session: RemoteServer) -> None:
    """The client closed the session: its container can go."""
    if session.remote is not None:
        threading.Thread(
            target=lambda: quiet(
                tasks.launcher,
                "POST",
                "/session/end",
                {"session": session.log.id},
                timeout=30,
                settings=session.settings.tasks,
            ),
            daemon=True,
        ).start()


def report(
    session: RemoteServer, op: str, detail: Wire, ms: float | None = None, err: object = None, cwd: str | None = None
) -> None:
    """Remote clients have no hooks: what they do outside the desktop is reported here, in the same form."""
    entry: Wire = {"op": op, "d": detail}
    if ms is not None:
        entry["ms"] = int(ms)
    if err:
        entry["err"] = str(err)[:500]
    # Preserve the performance note for the result rather than the journal report.
    with contextlib.suppress(DaemonError, DaemonUnavailable, OSError):
        session.daemon.call(
            "hook", event="remote", client=session.client_label, session=session.sid[:12], cwd=cwd, ops=[entry]
        )


def link(session: RemoteServer, path: str) -> str:
    """Where a client downloads a file of this machine (with its API key)."""
    return (session.base_url or "") + url_path(path, home=str(session.settings.home))
