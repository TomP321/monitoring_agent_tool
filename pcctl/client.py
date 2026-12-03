"""Tiny client for the daemon socket (stdlib only). Starts the daemon when it is not running."""

import json
import os
import socket
import subprocess
import sys
import time

from . import config


class DaemonError(RuntimeError):
    """An error reported by the daemon for this request."""


class DaemonUnavailable(RuntimeError):
    pass


def _connect(timeout):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    s.connect(config.SOCKET)
    return s


def start_daemon(wait=8.0):
    """Start the daemon (systemd user unit if installed, else a detached process) and wait for the socket."""
    started = False
    try:
        r = subprocess.run(["systemctl", "--user", "start", "pcctld.service"], capture_output=True, timeout=10)
        started = r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        pass
    if not started:
        os.makedirs(config.STATE_DIR, exist_ok=True)
        logf = open(os.path.join(config.STATE_DIR, "daemon.log"), "ab")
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
            _connect(0.5).close()
            return True
        except OSError:
            time.sleep(0.1)
    return False


class Client:
    def __init__(self, name=None, autostart=True, timeout=90.0):
        self.name = name
        self.agent = None  # {"kind", "key"} of the AI agent behind this client (see agent.py), if any
        self.autostart = autostart
        self.timeout = timeout
        self.sock = None
        self.rfile = None
        self.next_id = 0

    def _open(self):
        try:
            self.sock = _connect(self.timeout)
        except OSError as e:
            if not self.autostart:
                raise DaemonUnavailable(f"pcctl daemon is not running ({e})") from None
            if not start_daemon():
                raise DaemonUnavailable(
                    "could not start the pcctl daemon; try `pcctl doctor` or `journalctl --user -u pcctld -n 50`"
                ) from None
            self.sock = _connect(self.timeout)
        self.rfile = self.sock.makefile("rb")

    def close(self):
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
        self.sock = self.rfile = None

    def call(self, method, **params):
        if (
            self.name
            and "client" not in params
            and method in ("screenshot", "actions", "clipboard_get", "clipboard_set", "windows", "perf", "record")
        ):
            params["client"] = self.name
        if self.agent and "agent" not in params:
            params["agent"] = self.agent
        last = None
        for attempt in (0, 1):
            try:
                if self.sock is None:
                    self._open()
                self.next_id += 1
                req = {"id": self.next_id, "method": method, "params": params}
                self.sock.sendall(json.dumps(req).encode() + b"\n")
                line = self.rfile.readline()
                if not line:
                    raise ConnectionError("daemon closed the connection")
                resp = json.loads(line)
                break
            except (OSError, ValueError) as e:  # daemon restarted: reconnect once
                last = e
                self.close()
                if attempt or isinstance(e, socket.timeout):
                    raise DaemonUnavailable(f"pcctl daemon did not answer: {e}") from None
        else:  # pragma: no cover
            raise DaemonUnavailable(str(last))
        if "error" in resp:
            raise DaemonError(resp["error"])
        return resp.get("result")
