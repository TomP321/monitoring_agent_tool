"""Overlay activity, monitor placement and D-Bus refresh."""

from __future__ import annotations

import json
import time
from collections.abc import Iterable
from importlib import import_module
from typing import TYPE_CHECKING, Any

from .. import shell as shell_mod
from .models import (
    LEAKY_EXTENSION,
    MANUAL,
    MIN_EXTENSION,
    PER_MONITOR_EXTENSION,
    REFRESH_S,
    TTL_MS,
    USE_METHODS,
    Active,
)

if TYPE_CHECKING:
    from .state import Overlay

type Wire = dict[str, Any]


def default_index(overlay: Overlay) -> int:
    """Resolve the configured default monitor."""
    try:
        return int(overlay.default()) if overlay.default else 0
    except Exception:
        return 0


def use(overlay: Overlay, entry: Active, monitors: Iterable[int] | None, now: float) -> None:
    """Mark the monitors used by an agent."""
    mons = entry.mons
    if mons is None:
        return
    for index in monitors or ():
        mons[int(index)] = now
    if not monitors:
        mons[max(mons, key=mons.__getitem__) if mons else default_index(overlay)] = now


def note(overlay: Overlay, method: str, agent: object, params: Wire, monitors: Iterable[int] | None = None) -> None:
    """Update activity from one daemon request."""
    if not overlay.enabled or not isinstance(agent, dict):
        return
    key, kind, event = agent.get("key"), agent.get("kind"), agent.get("event")
    if not isinstance(key, str) or not key or key == MANUAL:
        return
    using = (
        method in USE_METHODS
        or (method == "windows" and (params.get("action") or "list") not in ("list", "state"))
        or (method == "record" and params.get("action") in ("start", "stop"))
    )
    now = time.monotonic()
    with overlay.lock:
        if event == "end":
            overlay.active.pop(key, None)
        elif using and event is None:
            entry = overlay.active.get(key)
            if entry is None or entry.mons is None:
                entry = overlay.active[key] = Active("other", now, None, {})
            entry.kind, entry.last, entry.until = kind if kind in overlay.colors else "other", now, None
            use(overlay, entry, monitors, now)
        elif key in overlay.active:
            overlay.active[key].last = now
        else:
            return
    refresh(overlay)


def alive(overlay: Overlay, agent: object) -> None:
    """Refresh an active agent without showing a new band."""
    if overlay.enabled and isinstance(agent, dict) and agent.get("key") in overlay.active:
        with overlay.lock:
            entry = overlay.active.get(agent["key"])
            if entry:
                entry.last = time.monotonic()


def using(overlay: Overlay) -> set[str]:
    """Return the keys of currently active agents."""
    now = time.monotonic()
    with overlay.lock:
        return {
            k for k, e in overlay.active.items() if now <= (e.until if e.until is not None else e.last + overlay.hold)
        }


def pin(overlay: Overlay, key: str, kind: str, seconds: float, monitors: Iterable[int] | None = None) -> None:
    """Hold the band for a recording."""
    if not overlay.enabled:
        return
    now = time.monotonic()
    with overlay.lock:
        entry = overlay.active[str(key)] = Active(
            kind if kind in overlay.colors else "other", now, now + max(1.0, float(seconds)), {}
        )
        use(overlay, entry, monitors, now)
    refresh(overlay)


def unpin(overlay: Overlay, key: str) -> None:
    """Release a recording band."""
    with overlay.lock:
        gone = overlay.active.pop(str(key), None)
    if gone is not None:
        refresh(overlay)


def manual(
    overlay: Overlay, kind: str | None = None, seconds: float = 5.0, monitors: Iterable[int] | None = None
) -> bool:
    """Preview or hide the band."""
    with overlay.lock:
        if kind is None:
            overlay.active.pop(MANUAL, None)
        else:
            now = time.monotonic()
            overlay.active[MANUAL] = Active(
                kind, now, now + max(0.5, float(seconds)), {int(m): now for m in monitors} if monitors else None
            )
    return refresh(overlay, force=True)


def current(overlay: Overlay, now: float) -> str | None:
    """Expire stale entries and return the latest kind."""
    for key, entry in list(overlay.active.items()):
        limit = entry.until if entry.until is not None else entry.last + overlay.hold
        if now > limit:
            del overlay.active[key]
    if not overlay.active:
        return None
    return max(overlay.active.values(), key=lambda e: e.last).kind


def areas_for(overlay: Overlay, now: float) -> dict[int, str] | None:
    """Return the latest kind for each monitor."""
    areas: dict[int, str] = {}
    when: dict[int, float] = {}
    for entry in overlay.active.values():
        mons = entry.mons
        if mons is None:
            return None
        if not mons:
            continue
        latest = max(mons, key=mons.__getitem__)
        for index, used in mons.items():
            if index != latest and now - used > overlay.hold:
                continue  # it moved on from this monitor a while ago
            if index not in when or used > when[index]:
                areas[index], when[index] = entry.kind, used
        for index in [i for i, used in mons.items() if i != latest and now - used > overlay.hold]:
            del mons[index]
    return areas


def extension_version(overlay: Overlay) -> int:
    """Read the current extension version."""
    state = overlay.shell.state(max_age=5.0)
    return int(state.get("version") or 0) if state else 0


def supported(overlay: Overlay) -> bool:
    """Check whether the extension supports the band."""
    return extension_version(overlay) >= MIN_EXTENSION


def refresh(overlay: Overlay, *, force: bool = False) -> bool:
    """Bring the shell indicator in line with the activity."""
    Gio = import_module("gi.repository.Gio")
    GLib = import_module("gi.repository.GLib")
    now = time.monotonic()
    with overlay.lock:
        want = current(overlay, now)
        areas = areas_for(overlay, now) if want is not None else None
        same = want == overlay.shown and areas == overlay.shown_areas
        if same and not force and (want is None or now - overlay.sent_t < REFRESH_S):
            return True
        if now < overlay.retry_t and not force:
            return False
        if not supported(overlay):
            overlay.retry_t = now + 10
            if want is not None and not overlay.warned:
                overlay.warned = True
                overlay.log(
                    "overlay: the running GNOME Shell has no (or an older) pcctl extension; "
                    "the band appears after the next logout/login"
                )
            overlay.shown = overlay.shown_areas = None
            return False
        payload: Wire = {"visible": want is not None}
        if want is not None:
            payload.update(color=overlay.colors.get(want, overlay.colors["other"]), ttl_ms=TTL_MS)
            if overlay.cfg.get("overlay_in_screenshots") or extension_version(overlay) == LEAKY_EXTENSION:
                payload["capture_visible"] = True
            where = origins(overlay, areas)
            if where is not None:
                payload["monitors"] = where
        try:
            overlay.shell.bus.call_sync(
                shell_mod.NAME,
                shell_mod.PATH,
                shell_mod.IFACE,
                "SetOverlay",
                GLib.Variant("(s)", (json.dumps(payload),)),
                None,
                Gio.DBusCallFlags.NONE,
                400,
                None,
            )
        except GLib.Error as e:
            overlay.retry_t = now + 10
            overlay.shown = overlay.shown_areas = None
            overlay.log(f"overlay: {e.message}")
            return False
        overlay.shown, overlay.shown_areas, overlay.sent_t = want, areas, now
        return True


def origins(overlay: Overlay, areas: dict[int, str] | None) -> list[list[int | str]] | None:
    """Translate monitor indices to shell coordinates."""
    if areas is None or overlay.layout is None or extension_version(overlay) < PER_MONITOR_EXTENSION:
        return None
    try:
        places = {m.index: (m.x, m.y) for m in overlay.layout()}
    except Exception:
        return None
    found: list[list[int | str]] = [
        [places[i][0], places[i][1], overlay.colors.get(kind, overlay.colors["other"])]
        for i, kind in sorted(areas.items())
        if i in places
    ]
    return found or None  # a monitor that is gone: better every monitor than none


def tick(overlay: Overlay) -> bool:
    """Expire silent agents and refresh the shell indicator."""
    if overlay.enabled and (overlay.active or overlay.shown is not None):
        try:
            refresh(overlay)
        except Exception as e:  # the indicator must never take the daemon down
            overlay.log(f"overlay: {e!r}")
    return True


def shutdown(overlay: Overlay) -> None:
    """Clear all activity and hide the band."""
    with overlay.lock:
        overlay.active.clear()
    if overlay.shown is not None:
        refresh(overlay, force=True)


def status(overlay: Overlay) -> Wire:
    """Return the historical overlay status record."""
    now = time.monotonic()
    with overlay.lock:
        agents = [
            {
                "key": k,
                "kind": e.kind,
                "idle_s": round(now - e.last, 1),
                "monitors": sorted(e.mons) if e.mons is not None else "all",
            }
            for k, e in overlay.active.items()
        ]
    state = overlay.shell.state() or {}  # fresh: this is what is on screen right now
    version = int(state.get("version") or 0)
    return {
        "enabled": overlay.enabled,
        "hold_s": overlay.hold,
        "colors": overlay.colors,
        "showing": overlay.shown,
        "agents": agents,
        "extension_version": state.get("version"),
        "supported": version >= MIN_EXTENSION,
        "in_screenshots_until_login": version == LEAKY_EXTENSION,
        "per_monitor": version >= PER_MONITOR_EXTENSION,
        "monitors": "all" if overlay.shown_areas is None else sorted(overlay.shown_areas),
        "on_screen": state.get("overlay"),
    }
