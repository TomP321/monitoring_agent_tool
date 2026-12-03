"""Monitor selection and pointer context for requests."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, cast

from .. import journal
from ..desktop import Monitor
from ..desktop.models import Pointer, Selector
from .models import UserError, Wire

if TYPE_CHECKING:
    from .state import Daemon


def layout(daemon: Daemon) -> list[Monitor]:
    """Read or reuse the current monitor geometry."""
    if daemon.desktop.sess is not None:
        return daemon.desktop.sess.mons
    at, mons = daemon.layout_cache
    if not mons or time.monotonic() - at > 5:
        mons = daemon.desktop.read_layout()
        daemon.layout_cache = (time.monotonic(), mons)
    return mons


def monitors_of(daemon: Daemon, method: str, params: Wire) -> set[int] | None:
    """Identify the monitors used by one request."""
    try:
        d, mons = daemon.desktop, daemon.layout()
        if method in ("screenshot", "record"):
            if method == "record" and params.get("action") != "start":
                return None
            if params.get("monitor") == "all":
                return {m.index for m in mons}
            return {d.choose(mons, params.get("monitor")).index}
        if method != "actions" or not isinstance(params.get("steps"), list):
            return None
        found = set()
        for step in params["steps"]:
            if not isinstance(step, dict) or step.get("op") not in (*journal.POINTER_OPS, "move"):
                continue
            if step.get("global") and step.get("x") is not None and step.get("y") is not None:
                gx, gy = float(step["x"]), float(step["y"])
                inside = [m for m in mons if m.x <= gx < m.x + m.w and m.y <= gy < m.y + m.h]
                found.add((inside[0] if inside else d.choose(mons)).index)
            elif step.get("x") is not None or step.get("path") or step.get("monitor") is not None:
                found.add(d.choose(mons, step.get("monitor")).index)
        return found or None
    except Exception:
        return None


def default_glide(daemon: Daemon) -> int:
    """Read the bounded configured pointer glide duration."""
    try:
        return max(0, min(int(daemon.cfg.get("pointer_glide_ms") or 0), 5000))
    except (TypeError, ValueError):
        return 0


def pointer_now(daemon: Daemon) -> Pointer | None:
    """Resolve the current pointer position from shell state."""
    try:
        st = daemon.shell.state()
        gx, gy = cast(Wire, st)["pointer"][0], cast(Wire, st)["pointer"][1]
        m, x, y = daemon.desktop.monitor_at(float(gx), float(gy))
        return m.index, x, y
    except Exception:
        return None


def where(daemon: Daemon, step: Wire) -> tuple[Selector, float, float]:
    """Resolve one action target to monitor pixel coordinates."""
    if step.get("x") is None or step.get("y") is None:
        raise UserError(f"{step.get('op')}: x and y are required")
    if step.get("global"):
        m, x, y = daemon.desktop.monitor_at(float(step["x"]), float(step["y"]))
        return m.index, x, y
    return step.get("monitor"), float(step["x"]), float(step["y"])
