"""Client for the optional `pcctl@local` GNOME Shell extension (windows, pointer position, keyboard layout)."""

import json
import time
from dataclasses import dataclass
from importlib import import_module
from typing import Any, Protocol, cast

NAME = "org.gnome.Shell"
PATH = "/local/pcctl/Shell"
IFACE = "local.pcctl.Shell"

HINT = (
    "the pcctl GNOME Shell extension is not loaded in this session "
    "(it is installed by `pcctl ensure` and becomes active after the next logout/login)"
)


class ShellUnavailable(RuntimeError):
    """The GNOME Shell extension is unavailable."""


type Wire = dict[str, Any]


class Variant(Protocol):
    """A D-Bus response variant."""

    def unpack(self) -> tuple[Any, ...]:
        """Unpack the result tuple."""
        ...


class Bus(Protocol):
    """The synchronous D-Bus connection supplied by the daemon."""

    def call_sync(self, *args: object) -> Variant:
        """Perform a synchronous D-Bus request."""
        ...


@dataclass(slots=True)
class Shell:
    """Connection state and cached extension availability."""

    bus: Bus
    avail: bool | None = None
    checked: float = 0.0
    cached_state: tuple[float, Wire | None] = (0.0, None)

    def available(self, max_age: float = 20) -> bool:
        """Check whether the extension is available."""
        return available(self, max_age)

    def state(self, max_age: float = 0.0) -> Wire | None:
        """Read the shell state."""
        return state(self, max_age)

    def windows(self) -> list[Wire]:
        """List windows."""
        return windows(self)

    def find(self, id: int | str | None = None, match: str | None = None) -> Wire:
        """Find a window by id or title."""
        return find(self, id, match)

    def activate(self, wid: int | str) -> object:
        """Activate a window."""
        return activate(self, wid)

    def close(self, wid: int | str) -> object:
        """Close a window."""
        return close(self, wid)

    def move_resize(self, wid: int | str, x: int = -1, y: int = -1, width: int = -1, height: int = -1) -> object:
        """Move or resize a window."""
        return move_resize(self, wid, x, y, width, height)

    def set_state(self, wid: int | str, action: str) -> object:
        """Set a window state."""
        return set_state(self, wid, action)

    def set_layout(self, index: int | str) -> object:
        """Set the keyboard layout."""
        return set_layout(self, index)


def call(shell: Shell, method: str, args: object = None, timeout: int = 1500) -> Variant:
    """Call the extension over D-Bus."""
    Gio = import_module("gi.repository.Gio")
    return shell.bus.call_sync(NAME, PATH, IFACE, method, args, None, Gio.DBusCallFlags.NONE, timeout, None)


def available(shell: Shell, max_age: float = 20) -> bool:
    """Refresh availability after its cache interval."""
    GLib = import_module("gi.repository.GLib")
    now = time.monotonic()
    if shell.avail is None or now - shell.checked > max_age:
        try:
            call(shell, "GetState", timeout=700)
            shell.avail = True
        except GLib.Error:
            shell.avail = False
        shell.checked = now
    return shell.avail


def require_available(shell: Shell) -> None:
    """Raise the historical error when the extension is absent."""
    if not available(shell):
        raise ShellUnavailable(HINT)


def state(shell: Shell, max_age: float = 0.0) -> Wire | None:
    """Shell state dict, or None when the extension is not available."""
    GLib = import_module("gi.repository.GLib")
    if not available(shell):
        return None
    now = time.monotonic()
    if max_age and shell.cached_state[1] is not None and now - shell.cached_state[0] <= max_age:
        return shell.cached_state[1]
    try:
        st = cast(Wire, json.loads(call(shell, "GetState").unpack()[0]))
    except (GLib.Error, ValueError):
        shell.avail, shell.checked = False, now
        return None
    shell.cached_state = (now, st)
    return st


def windows(shell: Shell) -> list[Wire]:
    """Read the window list from the extension."""
    require_available(shell)
    return cast(list[Wire], json.loads(call(shell, "ListWindows").unpack()[0]))


def find(shell: Shell, id: int | str | None = None, match: str | None = None) -> Wire:
    """Select the first matching window, or describe the available windows."""
    wins = windows(shell)
    if id is not None:
        hit = [w for w in wins if w.get("id") == int(id)]
    elif match:
        needle = str(match).lower()
        hit = [
            w
            for w in wins
            if needle
            in " ".join(str(w.get(k) or "") for k in ("title", "wm_class", "wm_class_instance", "app_id")).lower()
        ]
    else:
        raise ValueError("give a window `id` or a `match` text")
    if not hit:
        raise ValueError(
            f"no window matches {'id ' + str(id) if id is not None else repr(match)}; open windows: "
            + "; ".join(f"{w.get('id')}: {w.get('title')!r} ({w.get('wm_class')})" for w in wins[:20])
        )
    return hit[0]


def activate(shell: Shell, wid: int | str) -> object:
    """Activate a window."""
    require_available(shell)
    GLib = import_module("gi.repository.GLib")
    return call(shell, "ActivateWindow", GLib.Variant("(u)", (int(wid),))).unpack()[0]


def close(shell: Shell, wid: int | str) -> object:
    """Close a window."""
    require_available(shell)
    GLib = import_module("gi.repository.GLib")
    return call(shell, "CloseWindow", GLib.Variant("(u)", (int(wid),))).unpack()[0]


def move_resize(shell: Shell, wid: int | str, x: int = -1, y: int = -1, width: int = -1, height: int = -1) -> object:
    """Move or resize a window."""
    require_available(shell)
    GLib = import_module("gi.repository.GLib")
    return call(
        shell, "MoveResizeWindow", GLib.Variant("(uiiii)", (int(wid), int(x), int(y), int(width), int(height)))
    ).unpack()[0]


def set_state(shell: Shell, wid: int | str, action: str) -> object:
    """Change the window state."""
    require_available(shell)
    GLib = import_module("gi.repository.GLib")
    return call(shell, "SetWindowState", GLib.Variant("(us)", (int(wid), str(action)))).unpack()[0]


def set_layout(shell: Shell, index: int | str) -> object:
    """Set the keyboard layout."""
    require_available(shell)
    GLib = import_module("gi.repository.GLib")
    return call(shell, "SetLayout", GLib.Variant("(u)", (int(index),))).unpack()[0]
