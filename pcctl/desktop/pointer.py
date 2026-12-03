"""Pointer and key primitives, held input and retry."""

from __future__ import annotations

import contextlib
import itertools
import time
from collections.abc import Callable
from importlib import import_module
from typing import TYPE_CHECKING, cast

from .. import keys as K
from .models import (
    RD,
    RS,
    DesktopError,
    Monitor,
    Pointer,
    Selector,
    Session,
)

if TYPE_CHECKING:
    from .state import Desktop


def retry(desktop: Desktop, fn: Callable[[], None]) -> None:
    """Retry an input operation once after a session error."""
    GLib = import_module("gi.repository.GLib")
    try:
        desktop.ensure_open()
        return fn()
    except GLib.Error as e:
        desktop.log(f"input call failed ({e.message}); reopening session")
        desktop.close("error")
        desktop.ensure_open()
        return fn()


def absolute_motion(desktop: Desktop, m: Monitor, x: float, y: float) -> None:
    """Move the pointer to clamped monitor coordinates."""
    GLib = import_module("gi.repository.GLib")
    x = min(max(float(x), 0.0), (m.px_w or 1) - 1)
    y = min(max(float(y), 0.0), (m.px_h or 1) - 1)
    desktop.remote_call("NotifyPointerMotionAbsolute", GLib.Variant("(sdd)", (m.stream, x, y)))
    desktop.pointer = (m.index, x, y)


def move(
    desktop: Desktop,
    monitor: Selector,
    x: float,
    y: float,
    smooth: bool = False,  # noqa: FBT001, FBT002 - retain positional signature
    duration_ms: float = 150,
    start: Pointer | None = None,
) -> None:
    """Move or glide the pointer to the given monitor pixel."""

    def go() -> None:
        m = desktop.monitor(monitor)
        origin = start or desktop.pointer
        if smooth and duration_ms and duration_ms > 0 and origin:
            mons = cast(Session, desktop.sess).mons
            m0 = next((mm for mm in mons if mm.index == origin[0]), m)
            gx0, gy0 = m0.x + origin[1] / m0.scale, m0.y + origin[2] / m0.scale  # desktop coordinates
            gx1, gy1 = m.x + x / m.scale, m.y + y / m.scale
            steps = max(2, min(3000, int(duration_ms / 8)))
            t0 = time.monotonic()
            for i in range(1, steps):
                k = i / steps
                k = k * k * (3 - 2 * k)
                at, px, py = desktop.monitor_at(gx0 + (gx1 - gx0) * k, gy0 + (gy1 - gy0) * k)
                desktop.absolute_motion(at, px, py)
                wait = t0 + duration_ms / 1000 * i / steps - time.monotonic()
                if wait > 0:
                    time.sleep(wait)
        desktop.absolute_motion(m, x, y)

    desktop.retry(go)


def press_gap(desktop: Desktop, m: Monitor, x: float, y: float, code: int) -> None:
    """Respect the toolkit double-click interval between locations."""
    last, now = desktop.last_press, time.monotonic()
    if last is not None:
        lt, lm, lx, ly, lcode = last
        same = lm == m.index and lcode == code and abs(lx - x) <= 3 and abs(ly - y) <= 3
        left = desktop.dclick_s - (now - lt)
        if not same and left > 0:
            time.sleep(left)
    desktop.last_press = (time.monotonic(), m.index, x, y, code)


def button_event(desktop: Desktop, code: int, state: bool) -> None:  # noqa: FBT001 - retain positional signature
    """Send one button event and track held buttons."""
    GLib = import_module("gi.repository.GLib")
    desktop.remote_call("NotifyPointerButton", GLib.Variant("(ib)", (code, state)))
    if state:
        desktop.held_buttons.append(code)
    elif code in desktop.held_buttons:
        desktop.held_buttons.remove(code)


def keysym_event(desktop: Desktop, keysym: int, state: bool) -> None:  # noqa: FBT001 - retain positional signature
    """Send one keysym event and track held keys."""
    GLib = import_module("gi.repository.GLib")
    desktop.remote_call("NotifyKeyboardKeysym", GLib.Variant("(ub)", (keysym, state)))
    if state:
        desktop.held_keys.append(keysym)
    elif keysym in desktop.held_keys:
        desktop.held_keys.remove(keysym)


def release_held(desktop: Desktop, sess: Session | None = None) -> None:
    """Release all held keys and buttons in the session."""
    GLib = import_module("gi.repository.GLib")
    for code in list(desktop.held_buttons):
        with contextlib.suppress(Exception):
            desktop.call(
                RD,
                cast(Session, sess or desktop.sess).rd,
                RS,
                "NotifyPointerButton",
                GLib.Variant("(ib)", (code, False)),
                timeout=1000,
            )
    for ks in reversed(list(desktop.held_keys)):
        with contextlib.suppress(Exception):
            desktop.call(
                RD,
                cast(Session, sess or desktop.sess).rd,
                RS,
                "NotifyKeyboardKeysym",
                GLib.Variant("(ub)", (ks, False)),
                timeout=1000,
            )
    desktop.held_buttons, desktop.held_keys = [], []


def modifiers(desktop: Desktop, mods: str | list[str] | None) -> list[int]:
    """Resolve and validate modifier keysyms."""
    if not mods:
        return []
    if isinstance(mods, str):
        mods = [p for p in mods.replace(",", "+").split("+") if p.strip()]
    out = []
    for name in mods:
        canon, ks = K.name_keysym(name)
        if canon not in K.MODIFIERS:
            raise DesktopError(f"{name!r} is not a modifier key")
        out.append(ks)
    return out


def click(
    desktop: Desktop,
    monitor: Selector,
    x: float,
    y: float,
    button: int | str = "left",
    count: int = 1,
    mods: str | list[str] | None = None,
    hold_ms: float = 40,
) -> None:
    """Send a click or multiple clicks with optional modifiers."""
    code = desktop.button_code(button)
    modsyms = desktop.modifiers(mods)

    def go() -> None:
        m = desktop.monitor(monitor)
        desktop.absolute_motion(m, x, y)
        time.sleep(0.05)
        for ks in modsyms:
            desktop.keysym_event(ks, state=True)
        if modsyms:
            time.sleep(0.02)
        try:
            for i in range(max(1, int(count))):
                if i:
                    time.sleep(0.07)
                else:
                    desktop.press_gap(m, x, y, code)
                desktop.last_press = (time.monotonic(), m.index, x, y, code)
                desktop.button_event(code, state=True)
                time.sleep(hold_ms / 1000)
                desktop.button_event(code, state=False)
        finally:
            for ks in reversed(modsyms):
                desktop.keysym_event(ks, state=False)

    desktop.guarded(go)


def button_code(desktop: Desktop, button: int | str) -> int:
    """Resolve a button name or numeric code."""
    if isinstance(button, int):
        return button
    try:
        return K.BUTTONS[str(button).lower()]
    except KeyError:
        raise DesktopError(f"unknown mouse button {button!r} (left, right, middle, back, forward)") from None


def guarded(desktop: Desktop, go: Callable[[], None]) -> None:
    """Serialize an input operation and release held input on exit."""
    with desktop.input_lock:
        try:
            desktop.retry(go)
        finally:
            if desktop.sess is not None and (desktop.held_keys or desktop.held_buttons):
                desktop.release_held()
            desktop.last_used = time.monotonic()


def drag(
    desktop: Desktop,
    monitor: Selector,
    path: list[tuple[float, float]],
    button: int | str = "left",
    duration_ms: float = 500,
    mods: str | list[str] | None = None,
) -> None:
    """Follow a drag path with one held mouse button."""
    if len(path) < 2:
        raise DesktopError("drag needs at least two points")
    code = desktop.button_code(button)
    modsyms = desktop.modifiers(mods)

    def go() -> None:
        m = desktop.monitor(monitor)
        desktop.absolute_motion(m, *path[0])
        time.sleep(0.05)
        for ks in modsyms:
            desktop.keysym_event(ks, state=True)
        desktop.press_gap(m, path[0][0], path[0][1], code)
        desktop.button_event(code, state=True)
        time.sleep(0.09)
        try:
            segs = len(path) - 1
            per = max(duration_ms / segs, 40)
            for (x0, y0), (x1, y1) in itertools.pairwise(path):
                steps = max(4, min(120, int(per / 8)))
                for i in range(1, steps + 1):
                    k = i / steps
                    desktop.absolute_motion(m, x0 + (x1 - x0) * k, y0 + (y1 - y0) * k)
                    time.sleep(per / 1000 / steps)
            time.sleep(0.09)
        finally:
            desktop.button_event(code, state=False)
            for ks in reversed(modsyms):
                desktop.keysym_event(ks, state=False)

    desktop.guarded(go)


def scroll(
    desktop: Desktop,
    monitor: Selector = None,
    x: float | None = None,
    y: float | None = None,
    dx: float = 0,
    dy: float = 0,
    mods: str | list[str] | None = None,
) -> None:
    """Send discrete vertical and horizontal scroll events."""
    GLib = import_module("gi.repository.GLib")
    modsyms = desktop.modifiers(mods)

    def go() -> None:
        if x is not None and y is not None:
            desktop.absolute_motion(desktop.monitor(monitor), x, y)
            time.sleep(0.03)
        for ks in modsyms:
            desktop.keysym_event(ks, state=True)
        try:
            for axis, amount in ((0, dy), (1, dx)):
                steps = round(amount)
                step = 1 if steps > 0 else -1
                for unused_index in range(abs(steps)):
                    desktop.remote_call("NotifyPointerAxisDiscrete", GLib.Variant("(ui)", (axis, step)))
                    time.sleep(0.012)
        finally:
            for ks in reversed(modsyms):
                desktop.keysym_event(ks, state=False)

    desktop.guarded(go)


def button(desktop: Desktop, button: int | str, state: bool) -> None:  # noqa: FBT001 - retain positional signature
    """Change the held state of a mouse button."""
    desktop.guarded_raw(lambda: desktop.button_event(desktop.button_code(button), bool(state)))


def key_state(desktop: Desktop, key: str, state: bool) -> None:  # noqa: FBT001 - retain positional signature
    """Change the held state of a keyboard key."""
    unused_canonical, ks = K.name_keysym(key)
    desktop.guarded_raw(lambda: desktop.keysym_event(ks, bool(state)))


def guarded_raw(desktop: Desktop, go: Callable[[], None]) -> None:
    """Serialize a raw input operation without releasing held keys."""
    with desktop.input_lock:
        desktop.retry(go)
        desktop.last_used = time.monotonic()


def release_all(desktop: Desktop) -> None:
    """Release every key and button held by the session."""
    with desktop.input_lock:
        if desktop.sess is not None:
            desktop.release_held()
