"""Desktop session state and compatibility entry points."""

from __future__ import annotations

import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from importlib import import_module
from typing import Any

from ..desktop_libraries import gst_module
from . import bus, capture, clipboard, keyboard, layout, pointer, session
from .models import DC, DC_PATH, Clipboard, Monitor, Pointer, Selector, Session, Wire

type DbusResult = Any


@dataclass(init=False)
class Desktop:
    """State shared by the daemon's desktop requests."""

    cfg: Mapping[str, Any]
    log: Callable[[str], None]
    bus: Any
    state_lock: threading.RLock
    input_lock: threading.RLock
    sess: Session | None
    gen: int
    last_used: float
    pointer: Pointer | None
    last_press: tuple[float, int, float, float, int] | None
    dclick_s: float
    held_keys: list[int]
    held_buttons: list[int]
    sel_mimes: list[str]
    sel_owner_is_us: bool
    own_clip: Clipboard | None
    own_clip_since: float
    transfer_evt: threading.Event
    sel_evt: threading.Event
    keymap_fn: Callable[[int], set[int] | None] | None
    group_fn: Callable[[], int | None] | None
    group_count_fn: Callable[[], int] | None

    def __init__(self, cfg: Mapping[str, Any], log: Callable[[str], None]) -> None:
        Gio = import_module("gi.repository.Gio")
        Gst = gst_module()
        Gst.init(None)
        self.cfg, self.log = cfg, log
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        self.state_lock = threading.RLock()
        self.input_lock = threading.RLock()
        self.sess = None
        self.gen = 0
        self.last_used = 0.0
        self.pointer = None
        self.last_press = None
        try:
            ms = bus.gsettings("org.gnome.desktop.peripherals.mouse").get_int("double-click")
        except Exception:
            ms = 400
        self.dclick_s = (ms + 60) / 1000
        self.held_keys, self.held_buttons = [], []
        self.sel_mimes, self.sel_owner_is_us = [], False
        self.own_clip = None
        self.own_clip_since = 0.0
        self.transfer_evt = threading.Event()
        self.sel_evt = threading.Event()
        self.keymap_fn = None
        self.group_fn = None
        self.group_count_fn = None
        self.bus.signal_subscribe(
            DC,
            DC,
            "MonitorsChanged",
            DC_PATH,
            None,
            Gio.DBusSignalFlags.NONE,
            lambda *a: self.close("monitor layout changed"),
        )

    def call(
        self,
        dest: str,
        path: str,
        iface: str,
        method: str,
        args: object = None,
        timeout: int = 5000,
        fds: bool = False,  # noqa: FBT001, FBT002 - retain positional signature
    ) -> DbusResult:
        """Send one synchronous compositor request."""
        return bus.call(self, dest, path, iface, method, args, timeout, fds)

    def remote_call(self, method: str, args: object = None, **kw: Any) -> Any:  # noqa: ANN401 - PyGObject boundary
        """Send a request to the active remote desktop session."""
        return bus.remote_call(self, method, args, **kw)

    def read_layout(self) -> list[Monitor]:
        """Read and order the compositor monitor geometry."""
        return layout.read_layout(self)

    def monitors(self) -> list[Wire]:
        """Return monitor metadata without opening a session."""
        return layout.monitors(self)

    def choose(self, mons: list[Monitor], sel: Selector = None) -> Monitor:
        """Choose the requested or configured default monitor."""
        return layout.choose(self, mons, sel)

    def monitor(self, sel: Selector = None) -> Monitor:
        """Find a monitor in the open session."""
        return layout.monitor(self, sel)

    @staticmethod
    def pick(mons: list[Monitor], sel: Selector = None) -> Monitor:
        """Find a monitor by index, connector or display name."""
        return layout.pick(mons, sel)

    def monitor_at(self, gx: float, gy: float) -> tuple[Monitor, float, float]:
        """Convert global logical coordinates to monitor pixels."""
        return layout.monitor_at(self, gx, gy)

    def by_index(self, idx: int) -> Monitor:
        """Look up a monitor in the active session."""
        return layout.by_index(self, idx)

    def is_open(self) -> bool:
        """Report whether a remote desktop session is open."""
        return session.is_open(self)

    def ensure_open(self) -> Session:
        """Open the shared session on demand and return it."""
        return session.ensure_open(self)

    def open_session(self) -> None:
        """Open the remote desktop session and capture streams."""
        session.open_session(self)

    def start_capture(self, m: Monitor) -> None:
        """Attach the monitor sample and conversion pipelines."""
        session.start_capture(self, m)

    def area_grab(self, m: Monitor) -> None:
        """Obtain a first frame through a temporary area stream."""
        session.area_grab(self, m)

    def teardown(self, sess: Session) -> None:
        """Release the capture pipelines and compositor session."""
        session.teardown(self, sess)

    def on_closed(self, gen: int) -> None:
        """Discard state for a compositor-closed session."""
        session.on_closed(self, gen)

    def close(self, reason: str = "requested") -> bool:
        """Close the session and release held input."""
        return session.close(self, reason)

    def idle_check(self) -> None:
        """Close the session after its configured idle timeout."""
        session.idle_check(self)

    def wait_stable(
        self, m: Monitor, settle_ms: float | None = None, quiet_ms: float | None = None, max_ms: float | None = None
    ) -> bool:
        """Wait for a settled frame within the configured limit."""
        return capture.wait_stable(self, m, settle_ms, quiet_ms, max_ms)

    def grab(self, m: Monitor) -> tuple[Any, int, float]:
        """Return the latest RGB frame, sequence number and age."""
        return capture.grab(self, m)

    def screenshot(
        self,
        monitor: Selector = None,
        region: list[float] | None = None,
        max_side: int | None = None,
        max_pixels: int | None = None,
        fmt: str = "auto",
        scale: float | None = None,
        wait: Wire | None = None,
    ) -> Wire:
        """Crop, scale and encode a monitor image."""
        return capture.screenshot(self, monitor, region, max_side, max_pixels, fmt, scale, wait)

    def encode(self, pb: Any, fmt: str = "auto") -> tuple[bytes, str]:  # noqa: ANN401 - PyGObject boundary
        """Encode a pixbuf in the requested image format."""
        return capture.encode(self, pb, fmt)

    def retry(self, fn: Callable[[], None]) -> None:
        """Retry an input operation once after a session error."""
        pointer.retry(self, fn)

    def absolute_motion(self, m: Monitor, x: float, y: float) -> None:
        """Move the pointer to clamped monitor coordinates."""
        pointer.absolute_motion(self, m, x, y)

    def move(
        self,
        monitor: Selector,
        x: float,
        y: float,
        smooth: bool = False,  # noqa: FBT001, FBT002 - retain positional signature
        duration_ms: float = 150,
        start: Pointer | None = None,
    ) -> None:
        """Move or glide the pointer to the given monitor pixel."""
        pointer.move(self, monitor, x, y, smooth, duration_ms, start)

    def press_gap(self, m: Monitor, x: float, y: float, code: int) -> None:
        """Respect the toolkit double-click interval between locations."""
        pointer.press_gap(self, m, x, y, code)

    def button_event(self, code: int, state: bool) -> None:  # noqa: FBT001 - retain positional signature
        """Send one button event and track held buttons."""
        pointer.button_event(self, code, state)

    def keysym_event(self, keysym: int, state: bool) -> None:  # noqa: FBT001 - retain positional signature
        """Send one keysym event and track held keys."""
        pointer.keysym_event(self, keysym, state)

    def release_held(self, sess: Session | None = None) -> None:
        """Release all held keys and buttons in the session."""
        pointer.release_held(self, sess)

    def modifiers(self, mods: str | list[str] | None) -> list[int]:
        """Resolve and validate modifier keysyms."""
        return pointer.modifiers(self, mods)

    def click(
        self,
        monitor: Selector,
        x: float,
        y: float,
        button: int | str = "left",
        count: int = 1,
        mods: str | list[str] | None = None,
        hold_ms: float = 40,
    ) -> None:
        """Send a click or multiple clicks with optional modifiers."""
        pointer.click(self, monitor, x, y, button, count, mods, hold_ms)

    def button_code(self, button: int | str) -> int:
        """Resolve a button name or numeric code."""
        return pointer.button_code(self, button)

    def guarded(self, go: Callable[[], None]) -> None:
        """Serialize an input operation and release held input on exit."""
        pointer.guarded(self, go)

    def drag(
        self,
        monitor: Selector,
        path: list[tuple[float, float]],
        button: int | str = "left",
        duration_ms: float = 500,
        mods: str | list[str] | None = None,
    ) -> None:
        """Follow a drag path with one held mouse button."""
        pointer.drag(self, monitor, path, button, duration_ms, mods)

    def scroll(
        self,
        monitor: Selector = None,
        x: float | None = None,
        y: float | None = None,
        dx: float = 0,
        dy: float = 0,
        mods: str | list[str] | None = None,
    ) -> None:
        """Send discrete vertical and horizontal scroll events."""
        pointer.scroll(self, monitor, x, y, dx, dy, mods)

    def button(self, button: int | str, state: bool) -> None:  # noqa: FBT001 - retain positional signature
        """Change the held state of a mouse button."""
        pointer.button(self, button, state)

    def key_state(self, key: str, state: bool) -> None:  # noqa: FBT001 - retain positional signature
        """Change the held state of a keyboard key."""
        pointer.key_state(self, key, state)

    def guarded_raw(self, go: Callable[[], None]) -> None:
        """Serialize a raw input operation without releasing held keys."""
        pointer.guarded_raw(self, go)

    def release_all(self) -> None:
        """Release every key and button held by the session."""
        pointer.release_all(self)

    def key(self, keys: str, repeat: int = 1, hold_ms: float = 0) -> None:
        """Send a sequence of keyboard shortcuts."""
        keyboard.key(self, keys, repeat, hold_ms)

    def typable(self, ch: str) -> int | None:
        """Determine whether the current layout can type a character."""
        return keyboard.typable(self, ch)

    def type_text(
        self,
        text: str,
        delay_ms: float | None = None,
        paste: bool = False,  # noqa: FBT001, FBT002 - retain positional signature
        paste_keys: str = "ctrl+v",
    ) -> Wire:
        """Deliver text through key events and clipboard paste as needed."""
        return keyboard.type_text(self, text, delay_ms, paste, paste_keys)

    def paste_text(self, text: str, paste_keys: str) -> None:
        """Set the selection and send the configured paste shortcut."""
        keyboard.paste_text(self, text, paste_keys)

    def on_selection_owner(
        self,
        unused_connection: object,
        unused_sender: object,
        unused_path: object,
        unused_interface: object,
        unused_signal: object,
        params: Any,  # noqa: ANN401 - PyGObject boundary
    ) -> None:
        """Update selection ownership from the compositor signal."""
        clipboard.on_selection_owner(
            self, unused_connection, unused_sender, unused_path, unused_interface, unused_signal, params
        )

    def on_selection_transfer(
        self,
        unused_connection: object,
        unused_sender: object,
        unused_path: object,
        unused_interface: object,
        unused_signal: object,
        params: Any,  # noqa: ANN401 - PyGObject boundary
    ) -> None:
        """Start the worker for a requested clipboard transfer."""
        clipboard.on_selection_transfer(
            self, unused_connection, unused_sender, unused_path, unused_interface, unused_signal, params
        )

    def serve_transfer(self, mime: str, serial: int, clip: Clipboard | None) -> None:
        """Write selection bytes and acknowledge completion."""
        clipboard.serve_transfer(self, mime, serial, clip)

    def set_selection(self, mimes: list[str]) -> None:
        """Advertise the supplied clipboard MIME types."""
        clipboard.set_selection(self, mimes)

    def clipboard_set(self, text: str) -> int:
        """Make the session own a UTF-8 clipboard selection."""
        return clipboard.clipboard_set(self, text)

    def clipboard_get(self, want_image: bool = True) -> Wire:  # noqa: FBT001, FBT002 - retain positional signature
        """Read the current text or image selection."""
        return clipboard.clipboard_get(self, want_image)
