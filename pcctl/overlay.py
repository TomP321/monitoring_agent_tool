"""The coloured band around the screen that tells the user an agent is watching or controlling the desktop.

The band itself is drawn by the `pcctl@local` GNOME Shell extension; this module decides when and in which
colour. An agent becomes "active" the moment it captures the screen or injects input, stays active while it
keeps giving signs of life (further pc use, or any tool call reported by its hooks), and stops being active
when its turn ends (Stop / next prompt hook) or after `overlay_hold_s` of silence. The extension hides the band
by itself when it is not refreshed, so a crashed daemon can never leave it on screen.
"""

import json
import threading
import time

from gi.repository import Gio, GLib

from . import shell as shell_mod

COLORS = {"claude": "#D97757", "codex": "#8E8E93", "opencode": "#2EB88A", "other": "#4A90D9"}
KINDS = tuple(COLORS)
USE_METHODS = ("screenshot", "actions", "clipboard_get", "clipboard_set")
MIN_EXTENSION = 2            # first extension version with SetOverlay
LEAKY_EXTENSION = 2          # ...whose way of hiding the band from captures leaks video memory: with it
                             # (loaded until the next login) the band is simply left in the captures
REFRESH_S = 2.0
TTL_MS = 8000
MANUAL = "manual"


def _hex(value):
    value = str(value or "").strip()
    if len(value) == 7 and value[0] == "#":
        try:
            int(value[1:], 16)
            return value
        except ValueError:
            pass
    return None


class Overlay:
    def __init__(self, cfg, shell, log):
        self.cfg, self.shell, self.log = cfg, shell, log
        self.enabled = bool(cfg.get("overlay", True))
        self.hold = max(2.0, float(cfg.get("overlay_hold_s") or 45))
        self.colors = dict(COLORS)
        for kind, value in (cfg.get("overlay_colors") or {}).items():
            if _hex(value):
                self.colors[str(kind)] = _hex(value)
        self.lock = threading.Lock()
        self.active = {}             # key -> {"kind", "last", "until"}
        self.shown = None            # kind currently on screen
        self.sent_t = 0.0
        self.retry_t = 0.0
        self.warned = False

    # ------------------------------------------------------------------ events
    def note(self, method, agent, params):
        """Called for every daemon request that names its agent. Must never raise."""
        if not self.enabled or not isinstance(agent, dict):
            return
        key, kind, event = agent.get("key"), agent.get("kind"), agent.get("event")
        if not isinstance(key, str) or not key or key == MANUAL:
            return
        using = (method in USE_METHODS
                 or (method == "windows" and (params.get("action") or "list") not in ("list", "state"))
                 or (method == "record" and params.get("action") in ("start", "stop")))
        now = time.monotonic()
        with self.lock:
            if event == "end":
                self.active.pop(key, None)
            elif using and event is None:
                self.active[key] = {"kind": kind if kind in self.colors else "other", "last": now, "until": None}
            elif key in self.active:
                self.active[key]["last"] = now
            else:
                return
        self.refresh()

    def alive(self, agent):
        if self.enabled and isinstance(agent, dict) and agent.get("key") in self.active:
            with self.lock:
                entry = self.active.get(agent["key"])
                if entry:
                    entry["last"] = time.monotonic()

    def using(self):
        """Keys of the agents that are watching or controlling the desktop right now."""
        now = time.monotonic()
        with self.lock:
            return {k for k, e in self.active.items()
                    if now <= (e["until"] if e["until"] is not None else e["last"] + self.hold)}

    def pin(self, key, kind, seconds):
        """Keep the band on for something that outlives an agent's turn (a screen recording in progress),
        until `unpin` or `seconds` at the latest."""
        if not self.enabled:
            return
        now = time.monotonic()
        with self.lock:
            self.active[str(key)] = {"kind": kind if kind in self.colors else "other", "last": now,
                                     "until": now + max(1.0, float(seconds))}
        self.refresh()

    def unpin(self, key):
        with self.lock:
            gone = self.active.pop(str(key), None)
        if gone is not None:
            self.refresh()

    def manual(self, kind=None, seconds=5.0):
        """`pcctl overlay show|hide`: preview the band regardless of agent activity."""
        with self.lock:
            if kind is None:
                self.active.pop(MANUAL, None)
            else:
                now = time.monotonic()
                self.active[MANUAL] = {"kind": kind, "last": now, "until": now + max(0.5, float(seconds))}
        return self.refresh(force=True)

    # ------------------------------------------------------------------ state -> screen
    def _current(self, now):
        for key, entry in list(self.active.items()):
            limit = entry["until"] if entry["until"] is not None else entry["last"] + self.hold
            if now > limit:
                del self.active[key]
        if not self.active:
            return None
        return max(self.active.values(), key=lambda e: e["last"])["kind"]

    def extension_version(self):
        state = self.shell.state(max_age=5.0)
        return int(state.get("version") or 0) if state else 0

    def supported(self):
        return self.extension_version() >= MIN_EXTENSION

    def refresh(self, force=False):
        """Bring the screen in line with the state. Returns False when the band cannot be shown."""
        now = time.monotonic()
        with self.lock:
            want = self._current(now)
            if want == self.shown and not force and (want is None or now - self.sent_t < REFRESH_S):
                return True
            if now < self.retry_t and not force:
                return False
            if not self.supported():
                self.retry_t = now + 10
                if want is not None and not self.warned:
                    self.warned = True
                    self.log("overlay: the running GNOME Shell has no (or an older) pcctl extension; "
                             "the band appears after the next logout/login")
                self.shown = None
                return False
            payload = {"visible": want is not None}
            if want is not None:
                payload.update(color=self.colors.get(want, self.colors["other"]), ttl_ms=TTL_MS)
                if self.cfg.get("overlay_in_screenshots") or self.extension_version() == LEAKY_EXTENSION:
                    payload["capture_visible"] = True
            try:
                self.shell.bus.call_sync(shell_mod.NAME, shell_mod.PATH, shell_mod.IFACE, "SetOverlay",
                                         GLib.Variant("(s)", (json.dumps(payload),)), None,
                                         Gio.DBusCallFlags.NONE, 400, None)
            except GLib.Error as e:
                self.retry_t = now + 10
                self.shown = None
                self.log(f"overlay: {e.message}")
                return False
            self.shown, self.sent_t = want, now
            return True

    def tick(self):
        """Once a second on the main loop: expire silent agents and keep a visible band alive."""
        if self.enabled and (self.active or self.shown is not None):
            try:
                self.refresh()
            except Exception as e:      # the indicator must never take the daemon down
                self.log(f"overlay: {e!r}")
        return True

    def shutdown(self):
        with self.lock:
            self.active.clear()
        if self.shown is not None:
            self.refresh(force=True)

    def status(self):
        now = time.monotonic()
        with self.lock:
            agents = [{"key": k, "kind": e["kind"], "idle_s": round(now - e["last"], 1)}
                      for k, e in self.active.items()]
        state = self.shell.state() or {}          # fresh: this is what is on screen right now
        version = int(state.get("version") or 0)
        return {"enabled": self.enabled, "hold_s": self.hold, "colors": self.colors, "showing": self.shown,
                "agents": agents, "extension_version": state.get("version"),
                "supported": version >= MIN_EXTENSION, "in_screenshots_until_login": version == LEAKY_EXTENSION,
                "on_screen": state.get("overlay")}
