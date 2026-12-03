"""Tiny client for the daemon socket (stdlib only). Starts the daemon when it is not running."""

import contextlib
import json
import socket
import sys
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from . import configuration as config


class DaemonError(RuntimeError):
    """An error reported by the daemon for this request."""


class DaemonUnavailable(RuntimeError):
    """The daemon could not answer a request."""


def connect(timeout: float) -> socket.socket:
    """Connect to the configured Unix socket."""
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        s.settimeout(timeout)
        s.connect(config.SOCKET)
    except BaseException:
        s.close()
        raise
    return s


def start_daemon(wait: float = 8.0) -> bool:
    """Start the daemon (systemd user unit if installed, else a detached process) and wait for the socket."""
    import subprocess

    started = False
    try:
        r = subprocess.run(["systemctl", "--user", "start", "pcctld.service"], capture_output=True, timeout=10)
        started = r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        pass
    if not started:
        Path(config.STATE_DIR).mkdir(parents=True, exist_ok=True)
        logf = (Path(config.STATE_DIR) / "daemon.log").open("ab")
        subprocess.Popen(
            [sys.executable or "/usr/bin/python3", config.BIN, "daemon"],
            stdin=subprocess.DEVNULL,
            stdout=logf,
            stderr=logf,
            start_new_session=True,
            cwd="/",
        )
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        try:
            connect(0.5).close()
            return True
        except OSError:
            time.sleep(0.1)
    return False


@dataclass(init=False)
class Client:
    """Connection state for the daemon socket."""

    name: str | None
    agent: Mapping[str, object] | None
    autostart: bool
    timeout: float
    sock: socket.socket | None
    rfile: BinaryIO | None
    next_id: int

    def __init__(self, name: str | None = None, *, autostart: bool = True, timeout: float = 90.0) -> None:
        self.name = name
        self.agent = None
        self.autostart = autostart
        self.timeout = timeout
        self.sock = None
        self.rfile = None
        self.next_id = 0

    def call(self, method: str, **params: object) -> object:
        """Send one request and return its result."""
        return call(self, method, **params)

    def close(self) -> None:
        """Close the current connection."""
        close(self)


def open_connection(client: Client) -> None:
    """Open the connection, starting the daemon if configured."""
    try:
        client.sock = connect(client.timeout)
    except OSError as e:
        if not client.autostart:
            raise DaemonUnavailable(f"pcctl daemon is not running ({e})") from None
        if not start_daemon():
            raise DaemonUnavailable(
                "could not start the pcctl daemon; try `pcctl doctor` or `journalctl --user -u pcctld -n 50`"
            ) from None
        client.sock = connect(client.timeout)
    assert client.sock is not None
    client.rfile = client.sock.makefile("rb")


def close(client: Client) -> None:
    """Drop the socket and reader from the client state."""
    if client.sock is not None:
        with contextlib.suppress(OSError):
            client.sock.close()
    client.sock = None
    client.rfile = None


def call(client: Client, method: str, /, **params: object) -> object:
    """Exchange one JSON request and response, reconnecting once on failure."""
    if (
        client.name
        and "client" not in params
        and method in ("screenshot", "actions", "clipboard_get", "clipboard_set", "windows", "perf", "record")
    ):
        params["client"] = client.name
    if client.agent and "agent" not in params:
        params["agent"] = client.agent
    last = None
    for attempt in (0, 1):
        try:
            if client.sock is None:
                open_connection(client)
            client.next_id += 1
            req = {"id": client.next_id, "method": method, "params": params}
            assert client.sock is not None and client.rfile is not None
            client.sock.sendall(json.dumps(req).encode() + b"\n")
            line = client.rfile.readline()
            if not line:
                raise ConnectionError("daemon closed the connection")
            resp = json.loads(line)
            break
        except (OSError, ValueError) as e:  # daemon restarted: reconnect once
            last = e
            client.close()
            if attempt or isinstance(e, socket.timeout):
                raise DaemonUnavailable(f"pcctl daemon did not answer: {e}") from None
    else:  # pragma: no cover
        raise DaemonUnavailable(str(last))
    if "error" in resp:
        raise DaemonError(resp["error"])
    return resp.get("result")
