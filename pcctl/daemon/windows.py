"""Window operation RPC handlers."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from ..shell import ShellUnavailable
from .models import UserError, Wire

if TYPE_CHECKING:
    from .state import Daemon


def rpc_windows(
    daemon: Daemon,
    action: str = "list",
    id: int | str | None = None,
    match: str | None = None,
    x: int = -1,
    y: int = -1,
    width: int = -1,
    height: int = -1,
    state: str | None = None,
    client: str | None = None,
) -> Wire:
    """List, move or change a shell window."""
    sh = daemon.shell
    if action == "list":
        return {"windows": sh.windows(), "state": sh.state()}
    if action == "state":
        st = sh.state()
        if st is None:
            raise ShellUnavailable(__import__("pcctl.shell", fromlist=["HINT"]).HINT)
        return st
    win = sh.find(id, match)
    wid = win["id"]
    note = None
    if action in ("focus", "activate"):
        ok = sh.activate(wid)
    elif action == "close":
        ok = sh.close(wid)
    elif action in ("move", "resize", "move_resize"):
        ok = daemon.move_window(win, x, y, width, height)
    elif action in (
        "minimize",
        "unminimize",
        "maximize",
        "unmaximize",
        "fullscreen",
        "unfullscreen",
        "above",
        "unabove",
    ) or action.startswith(("monitor:", "workspace:")):
        ok = sh.set_state(wid, action)
        if action in ("unmaximize", "unfullscreen") and win.get("above"):
            daemon.settle_window(wid)
            daemon.reapply_above(wid)
        elif action == "above" and (win.get("maximized") or win.get("fullscreen")):
            note = (
                "GNOME does not keep a maximized or full-screen window above the others; the flag is "
                "set and takes effect once the window is restored with pcctl"
            )
    elif action == "set_state" and state:
        ok = sh.set_state(wid, state)
    else:
        raise UserError(f"unknown window action {action!r}")
    time.sleep(0.15)
    after = next((w for w in sh.windows() if w.get("id") == wid), None)
    return {"ok": bool(ok), "window": after or win, "note": note}


def window(daemon: Daemon, wid: int | str) -> Wire | None:
    """Find a currently visible shell window by ID."""
    return next((w for w in daemon.shell.windows() if w.get("id") == wid), None)


def settle_window(daemon: Daemon, wid: int | str, timeout: float = 1.5) -> Wire | None:
    """Wait until a window leaves fullscreen or maximized state."""
    deadline = time.monotonic() + timeout
    w = daemon.window(wid)
    while w and (w.get("maximized") or w.get("fullscreen")) and time.monotonic() < deadline:
        time.sleep(0.05)
        w = daemon.window(wid)
    time.sleep(0.12)
    return w


def reapply_above(daemon: Daemon, wid: int | str) -> None:
    """Reapply the above-window flag after restoring a window."""
    # Mutter only applies the above layer after a window is restored.
    daemon.shell.set_state(wid, "unabove")
    daemon.shell.set_state(wid, "above")


def move_window(daemon: Daemon, win: Wire, x: int, y: int, width: int, height: int) -> object:
    """Restore, move and verify the requested window geometry."""
    sh, wid = daemon.shell, win["id"]
    was_special = win.get("fullscreen") or win.get("maximized")
    if win.get("fullscreen"):
        sh.set_state(wid, "unfullscreen")
    if win.get("maximized"):
        sh.set_state(wid, "unmaximize")
    if was_special:
        daemon.settle_window(wid)
    ok = sh.move_resize(wid, x, y, width, height)
    for unused_attempt in range(2):  # verify the position really took, retry if not
        time.sleep(0.2)
        w = daemon.window(wid)
        if not w or all(want == -1 or w.get(key) == want for key, want in (("x", x), ("y", y))):
            break
        ok = sh.move_resize(wid, x, y, width, height)
    if was_special and win.get("above"):
        daemon.reapply_above(wid)
    return ok
