"""Client for the optional `pcctl@local` GNOME Shell extension (windows, pointer position, keyboard layout)."""

import json
import time

from gi.repository import Gio, GLib

NAME = "org.gnome.Shell"
PATH = "/local/pcctl/Shell"
IFACE = "local.pcctl.Shell"

HINT = ("the pcctl GNOME Shell extension is not loaded in this session "
        "(it is installed by `pcctl ensure` and becomes active after the next logout/login)")


class ShellUnavailable(RuntimeError):
    pass


class Shell:
    def __init__(self, bus):
        self.bus = bus
        self._avail = None
        self._checked = 0.0
        self._state = (0.0, None)

    def _call(self, method, args=None, timeout=1500):
        return self.bus.call_sync(NAME, PATH, IFACE, method, args, None, Gio.DBusCallFlags.NONE, timeout, None)

    def available(self, max_age=20):
        now = time.monotonic()
        if self._avail is None or now - self._checked > max_age:
            try:
                self._call("GetState", timeout=700)
                self._avail = True
            except GLib.Error:
                self._avail = False
            self._checked = now
        return self._avail

    def _need(self):
        if not self.available():
            raise ShellUnavailable(HINT)

    def state(self, max_age=0.0):
        """Shell state dict, or None when the extension is not available."""
        if not self.available():
            return None
        now = time.monotonic()
        if max_age and self._state[1] is not None and now - self._state[0] <= max_age:
            return self._state[1]
        try:
            st = json.loads(self._call("GetState").unpack()[0])
        except (GLib.Error, ValueError):
            self._avail, self._checked = False, now
            return None
        self._state = (now, st)
        return st

    def windows(self):
        self._need()
        return json.loads(self._call("ListWindows").unpack()[0])

    def find(self, id=None, match=None):
        wins = self.windows()
        if id is not None:
            hit = [w for w in wins if w.get("id") == int(id)]
        elif match:
            needle = str(match).lower()
            hit = [w for w in wins if needle in " ".join(str(w.get(k) or "") for k in
                                                         ("title", "wm_class", "wm_class_instance", "app_id")).lower()]
        else:
            raise ValueError("give a window `id` or a `match` text")
        if not hit:
            raise ValueError(f"no window matches {'id ' + str(id) if id is not None else repr(match)}; open windows: "
                             + "; ".join(f"{w.get('id')}: {w.get('title')!r} ({w.get('wm_class')})" for w in wins[:20]))
        return hit[0]

    def activate(self, wid):
        self._need()
        return self._call("ActivateWindow", GLib.Variant("(u)", (int(wid),))).unpack()[0]

    def close(self, wid):
        self._need()
        return self._call("CloseWindow", GLib.Variant("(u)", (int(wid),))).unpack()[0]

    def move_resize(self, wid, x=-1, y=-1, width=-1, height=-1):
        self._need()
        return self._call("MoveResizeWindow", GLib.Variant("(uiiii)", (int(wid), int(x), int(y), int(width),
                                                                         int(height)))).unpack()[0]

    def set_state(self, wid, action):
        self._need()
        return self._call("SetWindowState", GLib.Variant("(us)", (int(wid), str(action)))).unpack()[0]

    def set_layout(self, index):
        self._need()
        return self._call("SetLayout", GLib.Variant("(u)", (int(index),))).unpack()[0]
