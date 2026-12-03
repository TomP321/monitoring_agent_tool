"""Monitor geometry and selection."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from .models import (
    DC,
    DC_PATH,
    DesktopError,
    Monitor,
    Selector,
    Session,
    Wire,
)

if TYPE_CHECKING:
    from .state import Desktop


def read_layout(desktop: Desktop) -> list[Monitor]:
    """Read and order the compositor monitor geometry."""
    state = desktop.call(DC, DC_PATH, DC, "GetCurrentState").unpack()
    unused_serial, phys, logical, unused_properties = state
    names, sizes = {}, {}
    for spec, modes, props in phys:
        names[spec[0]] = props.get("display-name") or f"{spec[1]} {spec[2]}".strip()
        for mode in modes:
            if mode[6].get("is-current"):
                sizes[spec[0]] = (mode[1], mode[2])
    mons = []
    for lm in logical:
        x, y, scale, transform, primary, specs = lm[0], lm[1], lm[2], lm[3], lm[4], lm[5]
        if not specs:
            continue
        mons.append((not primary, x, y, specs[0][0], scale, primary, transform))
    mons.sort()
    out = []
    for i, (unused_primary, x, y, conn, scale, primary, transform) in enumerate(mons):
        pw, ph = sizes.get(conn, (0, 0))
        if transform in (1, 3, 5, 7):  # rotated by 90/270 degrees
            pw, ph = ph, pw
        m = Monitor(i, conn, names.get(conn, conn), x, y, round(pw / scale), round(ph / scale), scale, primary)
        out.append(m)
    return out


def monitors(desktop: Desktop) -> list[Wire]:
    """Return monitor metadata without opening a session."""
    s = desktop.sess
    mons = s.mons if s else desktop.read_layout()
    return [m.info() for m in mons]


def choose(desktop: Desktop, mons: list[Monitor], sel: Selector = None) -> Monitor:
    """Choose the requested or configured default monitor."""
    if sel not in (None, ""):
        return pick(mons, sel)
    want = desktop.cfg.get("default_monitor")
    try:
        return pick(mons, want) if want not in (None, "") else mons[0]
    except (DesktopError, ValueError, TypeError):
        return mons[0]


def monitor(desktop: Desktop, sel: Selector = None) -> Monitor:
    """Find a monitor in the open session."""
    return desktop.choose(desktop.ensure_open().mons, sel)


def pick(mons: list[Monitor], sel: Selector = None) -> Monitor:
    """Find a monitor by index, connector or display name."""
    if sel is None or sel == "":
        return mons[0]
    if isinstance(sel, str) and not sel.lstrip("-").isdigit():
        for m in mons:
            if sel.lower() in (m.connector.lower(), m.name.lower()):
                return m
        raise DesktopError(
            f"unknown monitor {sel!r}; available: " + ", ".join(f"{m.index}={m.connector}" for m in mons)
        )
    idx = int(sel)
    if not 0 <= idx < len(mons):
        raise DesktopError(f"monitor index {idx} out of range (0..{len(mons) - 1})")
    return mons[idx]


def monitor_at(desktop: Desktop, gx: float, gy: float) -> tuple[Monitor, float, float]:
    """Convert global logical coordinates to monitor pixels."""
    s = desktop.ensure_open()
    best = None
    for m in s.mons:
        if m.x <= gx < m.x + m.w and m.y <= gy < m.y + m.h:
            best = m
            break
    if best is None:
        best = min(
            s.mons,
            key=lambda m: max(m.x - gx, 0, gx - (m.x + m.w - 1)) ** 2 + max(m.y - gy, 0, gy - (m.y + m.h - 1)) ** 2,
        )
    return best, (gx - best.x) * best.scale, (gy - best.y) * best.scale


def by_index(desktop: Desktop, idx: int) -> Monitor:
    """Look up a monitor in the active session."""
    return cast(Session, desktop.sess).mons[idx]
