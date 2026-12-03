"""Status, hook, session and overlay RPC handlers."""

from __future__ import annotations

import os
import time
from importlib import import_module
from typing import TYPE_CHECKING

from .. import __version__, activity, journal
from ..desktop.models import Selector
from ..overlay import KINDS as OVERLAY_KINDS
from ..shell import ShellUnavailable
from .models import UserError, Wire

if TYPE_CHECKING:
    from .state import Daemon


def rpc_ping(daemon: Daemon) -> Wire:
    """Return the daemon version and process ID."""
    return {"ok": True, "version": __version__, "pid": os.getpid()}


def rpc_status(daemon: Daemon) -> Wire:
    """Report session, extension and service status."""
    ext = daemon.shell.available(max_age=5)
    return {
        "version": __version__,
        "pid": os.getpid(),
        "uptime_s": int(time.time() - daemon.started),
        "session_open": daemon.desktop.is_open(),
        "monitors": daemon.desktop.monitors(),
        "shell_extension": ext,
        "keymap_lookup": daemon.keymap.display is not None,
        "layout_group": daemon.keymap.current_group(),
        "perf": daemon.perf is not None,
        "perf_error": daemon.perf_import_error,
        "config_error": daemon.cfg.get("_config_error"),
        "idle_close_s": daemon.cfg["idle_close_s"],
        "overlay": daemon.overlay.status(),
        "recording": daemon.recorder.status()["active"],
        "journal": {
            "enabled": daemon.journal.enabled,
            "text": daemon.journal.text,
            "tools": bool(daemon.cfg.get("journal_tools", True)),
            "path": daemon.journal.path,
            "failing": daemon.journal.failing,
        },
    }


def rpc_agents(daemon: Daemon) -> Wire:
    """Return the live agent snapshot."""
    return daemon.tracker.snapshot(desktop=daemon.overlay.using())


def rpc_hook(
    daemon: Daemon,
    event: str,
    client: str | None = None,
    session: str | None = None,
    cwd: str | None = None,
    model: str | None = None,
    call: object = None,
    ops: object = None,
) -> Wire:
    """Apply an agent hook event and return a performance note."""
    who = getattr(daemon.ctx, "agent", None)
    if who and not who.get("key"):
        who = None
    ops = [o for o in ops if isinstance(o, dict) and o.get("op")][:50] if isinstance(ops, list) else []
    if event == "pre-tool":
        for o in ops[:1]:
            daemon.tracker.begin(who, o["op"], journal.describe(o), session=session, cwd=cwd, call=call)
        daemon.tracker.about(who, model=model)
        return {}
    if event in ("post-tool", "tool-failed"):
        daemon.tracker.finish(who, call)
    if who and daemon.cfg.get("journal_tools", True):
        for o in ops:
            daemon.write_entry(activity.make_entry(o, who, client=client, session=session, cwd=cwd, model=model))
        daemon.tracker.about(who, model=model)
    if event in ("session-start", "prompt", "post-tool") and client:
        return daemon.perf_changes(client, force=event == "session-start")
    return {}


def rpc_monitors(daemon: Daemon) -> list[Wire]:
    """List the available monitors."""
    return daemon.desktop.monitors()


def rpc_session(daemon: Daemon, action: str = "status") -> Wire:
    """Open, close, release or inspect the session."""
    if action == "open":
        daemon.desktop.ensure_open()
    elif action == "close":
        daemon.desktop.close("requested")
    elif action == "release":
        daemon.desktop.release_all()
    elif action != "status":
        raise UserError("action must be open, close, release or status")
    return {"session_open": daemon.desktop.is_open()}


def rpc_shutdown(daemon: Daemon) -> Wire:
    """Schedule daemon shutdown on the main loop."""
    GLib = import_module("gi.repository.GLib")
    GLib.idle_add(daemon.quit_loop)
    return {"ok": True}


def rpc_overlay(
    daemon: Daemon, action: str = "status", kind: str = "claude", seconds: float = 5, monitor: Selector = None
) -> Wire:
    """Preview or report the agent band."""
    ov = daemon.overlay
    if action == "show":
        if kind not in OVERLAY_KINDS:
            raise UserError(f"kind must be one of {', '.join(OVERLAY_KINDS)}")
        if not ov.supported():
            raise ShellUnavailable(
                "the band needs the updated pcctl GNOME Shell extension, which loads at the next logout/login"
            )
        ov.manual(
            kind,
            seconds,
            None if monitor in (None, "", "all") else [daemon.desktop.choose(daemon.layout(), monitor).index],
        )
    elif action == "hide":
        ov.manual(None)
    elif action != "status":
        raise UserError("action must be show, hide or status")
    return ov.status()
