"""Unix socket transport, dispatch and daemon lifecycle."""

from __future__ import annotations

import contextlib
import json
import os
import signal
import socket
import socketserver
import struct
import threading
import time
import traceback
from importlib import import_module
from typing import TYPE_CHECKING, cast

from .. import __version__, journal
from ..desktop import DesktopError
from ..keys import KeyError_
from ..shell import ShellUnavailable
from .models import UserError, Wire, log

if TYPE_CHECKING:
    from .state import Daemon


def handle(daemon: Daemon, req: object, peer: int | None = None) -> Wire:
    """Handle a request and journal its result."""
    if not isinstance(req, dict):
        return {"id": None, "error": "a request must be a JSON object"}
    raw_params = req.get("params")
    params = raw_params if isinstance(raw_params, dict) else {}
    ctx = daemon.ctx
    ctx.agent = params.get("agent") if isinstance(params.get("agent"), dict) else None
    ctx.client, ctx.peer, ctx.req, ctx.failed = params.get("client"), peer, next(daemon.req_n), False
    t0 = time.monotonic()
    resp = daemon.dispatch(req)
    try:
        method, error = cast(str, req.get("method")), resp.get("error")
        if method == "actions":  # its steps were recorded one by one as they ran
            if error is not None and not ctx.failed:
                steps = params.get("steps")
                daemon.record("actions", {"steps": len(steps) if isinstance(steps, list) else 0}, t0, error=error)
        else:
            what = journal.request_entry(
                method, params, None if error is not None else resp.get("result"), text=daemon.journal.text
            )
            if what:
                daemon.record(what[0], what[1], t0, focus=what[2], error=error)
    except Exception:
        log(traceback.format_exc())
    return resp


def dispatch(daemon: Daemon, req: Wire) -> Wire:
    """Dispatch a JSON request and retain its error response format."""
    GLib = import_module("gi.repository.GLib")
    rid = req.get("id")
    agent = None
    try:
        fn = daemon.methods.get(cast(str, req.get("method")))
        if fn is None:
            raise UserError(f"unknown method {req.get('method')!r}")
        params = dict(req.get("params") or {})
        agent = params.pop("agent", None)
        if agent is not None:
            try:  # show the band before the pointer moves
                daemon.overlay.note(
                    cast(str, req.get("method")),
                    agent,
                    params,
                    daemon.monitors_of(cast(str, req.get("method")), params),
                )
            except Exception:
                log(traceback.format_exc())
        return {"id": rid, "result": fn(**params)}
    except (UserError, DesktopError, KeyError_, ShellUnavailable, ValueError) as e:
        return {"id": rid, "error": str(e)}
    except TypeError as e:
        if "rpc_" in str(e) or "argument" in str(e):
            return {"id": rid, "error": f"bad parameters: {e}"}
        log(traceback.format_exc())
        return {"id": rid, "error": f"internal error: {e!r}"}
    except GLib.Error as e:
        log(traceback.format_exc())
        return {"id": rid, "error": f"desktop call failed: {e.message}"}
    except Exception as e:
        log(traceback.format_exc())
        return {"id": rid, "error": f"internal error: {e!r}"}
    finally:
        if agent is not None:  # a long action must not count as silence
            try:
                daemon.overlay.alive(agent)
            except Exception as error:
                log(f"overlay update failed: {error!r}")


def serve(daemon: Daemon) -> int:
    """Run the private Unix socket server and desktop loop."""
    GLib = import_module("gi.repository.GLib")

    class Handler(socketserver.StreamRequestHandler):
        """A peer connection to the Unix socket."""

        def handle(self) -> None:
            """Read and answer requests on this stream."""
            try:  # who is on the other end, as the kernel knows it
                peer = struct.unpack(
                    "3i", self.request.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
                )[0]
            except (OSError, struct.error):
                peer = None
            for raw_line in self.rfile:
                raw = raw_line.strip()
                if not raw:
                    continue
                try:
                    req = json.loads(raw)
                except ValueError:
                    resp = {"id": None, "error": "invalid JSON"}
                else:
                    resp = daemon.handle(req, peer)
                try:
                    self.wfile.write(json.dumps(resp, ensure_ascii=False).encode() + b"\n")
                    self.wfile.flush()
                except OSError:
                    return

    class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
        """Handle independent connections concurrently."""

        daemon_threads = True
        allow_reuse_address = True

    if daemon.settings.socket.exists():
        probe = socket.socket(socket.AF_UNIX)
        try:
            probe.settimeout(0.5)
            probe.connect(str(daemon.settings.socket))
        except OSError:
            daemon.settings.socket.unlink()  # stale socket from a dead daemon
        else:
            probe.close()
            log("another pcctl daemon is already running; exiting")
            return 0
    old = os.umask(0o177)
    try:
        server = Server(str(daemon.settings.socket), Handler)
    finally:
        os.umask(old)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    GLib.timeout_add_seconds(10, daemon.tick)
    GLib.timeout_add_seconds(1, daemon.overlay.tick)
    for sig in (signal.SIGTERM, signal.SIGINT):
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, sig, daemon.quit_loop)
    log(f"pcctl daemon {__version__} listening on {daemon.settings.socket!s}")
    try:
        daemon.loop.run()
    finally:
        try:
            daemon.recorder.stop_all("daemon exit")
        except Exception:
            log(traceback.format_exc())
        with contextlib.suppress(Exception):
            daemon.overlay.shutdown()
        try:
            daemon.desktop.close("daemon exit")
        finally:
            with contextlib.suppress(OSError):
                daemon.settings.socket.unlink()
    return 0


def tick(daemon: Daemon) -> bool:
    """Check the desktop session for idleness."""
    try:
        daemon.desktop.idle_check()
    except Exception:
        log(traceback.format_exc())
    return True


def quit_loop(daemon: Daemon) -> bool:
    """Stop the GLib event loop."""
    daemon.loop.quit()
    return False
