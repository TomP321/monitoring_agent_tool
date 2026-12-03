"""Keymap cache and accessibility fallback state."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from importlib import import_module
from typing import Any, TypeVar

from ..desktop import gsettings
from ..shell import Shell
from .models import log

Result = TypeVar("Result")


@dataclass(init=False)
class Keymap:
    """Cached GDK keymap and active keyboard layout."""

    shell: Shell
    display: Any
    settings: Any
    cache: dict[int, set[int]]
    cache_t: float
    atspi: Any
    atspi_group: int | None
    atspi_t: float
    main_thread: int

    def __init__(self, shell: Shell) -> None:
        gi = import_module("gi")
        self.shell = shell
        self.display = None
        self.cache = {}
        self.cache_t = 0.0
        self.atspi, self.atspi_group, self.atspi_t = None, None, -10.0
        self.main_thread = threading.get_ident()
        try:
            gi.require_version("Gtk", "4.0")
            gi.require_version("Gdk", "4.0")
            Gdk = import_module("gi.repository.Gdk")
            Gtk = import_module("gi.repository.Gtk")

            if Gtk.init_check():
                self.display = Gdk.Display.get_default()
        except Exception as e:
            log(f"keymap lookup unavailable ({e}); assuming a Latin layout")
        try:
            self.settings = gsettings("org.gnome.desktop.input-sources")
        except Exception:
            self.settings = None

    def on_main(self, fn: Callable[[], Result], timeout: float = 1.0) -> Result | None:
        """Run a keymap query on the main loop."""
        return on_main(self, fn, timeout)

    def groups(self, keysym: int) -> set[int] | None:
        """Return the cached layout groups for a keysym."""
        return groups(self, keysym)

    def source_count(self) -> int:
        """Return the configured number of keyboard layouts."""
        return source_count(self)

    def current_group(self) -> int | None:
        """Resolve the current layout from shell or accessibility state."""
        return current_group(self)

    def atspi_layout(self) -> int | None:
        """Read the visible input-source label from the accessibility tree."""
        return atspi_layout(self)


def on_main[Result](keymap: Keymap, fn: Callable[[], Result], timeout: float = 1.0) -> Result | None:
    """Run a keymap query on the main loop."""
    GLib = import_module("gi.repository.GLib")
    if threading.get_ident() == keymap.main_thread:
        return fn()
    box: list[Result | Exception] = []
    done = threading.Event()

    def run() -> bool:
        try:
            box.append(fn())
        except Exception as e:
            box.append(e)
        done.set()
        return False

    GLib.idle_add(run)
    if not done.wait(timeout) or isinstance(box[0], Exception):
        return None
    result = box[0]
    return None if isinstance(result, Exception) else result


def groups(keymap: Keymap, keysym: int) -> set[int] | None:
    """Return the cached layout groups for a keysym."""
    if keymap.display is None:
        return None
    now = time.monotonic()
    if now - keymap.cache_t > 5:
        keymap.cache, keymap.cache_t = {}, now
    if keysym not in keymap.cache:

        def look() -> set[int]:
            ok, keys = keymap.display.map_keyval(keysym)
            return {k.group for k in keys} if ok and keys else set()

        res = on_main(keymap, look)
        if res is None:
            return None
        keymap.cache[keysym] = res
    return keymap.cache[keysym]


def source_count(keymap: Keymap) -> int:
    """Return the configured number of keyboard layouts."""
    try:
        return max(1, min(3, len(keymap.settings.get_value("sources").unpack())))
    except Exception:
        return 1


def current_group(keymap: Keymap) -> int | None:
    """Resolve the current layout from shell or accessibility state."""
    st = keymap.shell.state(max_age=1.0)
    if (
        st
        and isinstance(st.get("layout"), dict)
        and (st["layout"].get("index") or 0) >= 0
        and st["layout"].get("index") is not None
    ):
        return int(st["layout"]["index"]) % 3
    if source_count(keymap) == 1:
        return 0
    now = time.monotonic()
    if now - keymap.atspi_t > 1.5:
        keymap.atspi_group = on_main(keymap, keymap.atspi_layout, timeout=2.0)
        keymap.atspi_t = now
    return keymap.atspi_group


def atspi_layout(keymap: Keymap) -> int | None:
    """Read the visible input-source label from the accessibility tree."""
    gi = import_module("gi")
    try:
        if keymap.atspi is None:
            gi.require_version("Atspi", "2.0")
            Atspi = import_module("gi.repository.Atspi")

            Atspi.init()
            keymap.atspi = Atspi
        Atspi = keymap.atspi
        desktop = Atspi.get_desktop(0)
        shell = None
        for i in range(desktop.get_child_count()):
            app = desktop.get_child_at_index(i)
            if app is not None and app.get_name() == "gnome-shell":
                shell = app
                break
        if shell is None:
            return None
        want = len(keymap.settings.get_value("sources").unpack())

        def labels_of(menu: Any) -> list[Any] | None:  # noqa: ANN401 - AT-SPI boundary
            if menu.get_child_count() != 1:
                return None
            box = menu.get_child_at_index(0)
            kids = [box.get_child_at_index(i) for i in range(box.get_child_count())]
            if len(kids) != want or any(
                k is None or k.get_role_name() != "label" or not 0 < len(k.get_name() or "") <= 4 for k in kids
            ):
                return None
            return kids

        def find(node: Any, depth: int) -> list[Any] | None:  # noqa: ANN401 - AT-SPI boundary
            if depth > 8:
                return None
            for i in range(node.get_child_count()):
                c = node.get_child_at_index(i)
                if c is None:
                    continue
                if c.get_role_name() == "menu":
                    kids = labels_of(c)
                    if kids:
                        return kids
                r = find(c, depth + 1)
                if r:
                    return r
            return None

        kids = find(shell, 0)
        if not kids:
            return None
        showing = [i for i, k in enumerate(kids) if k.get_state_set().contains(Atspi.StateType.SHOWING)]
        return showing[0] % 3 if len(showing) == 1 else None
    except Exception:
        return None
