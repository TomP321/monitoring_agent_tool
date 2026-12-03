"""Mutter session creation, capture streams and teardown."""

from __future__ import annotations

import contextlib
import threading
import time
from importlib import import_module
from typing import TYPE_CHECKING, Any, cast

from ..desktop_libraries import gst_module
from .models import (
    PROPS,
    RD,
    RD_PATH,
    RS,
    SC,
    SC_PATH,
    DesktopError,
    Monitor,
    Session,
)

if TYPE_CHECKING:
    from .state import Desktop


def is_open(desktop: Desktop) -> bool:
    """Report whether a remote desktop session is open."""
    return desktop.sess is not None


def ensure_open(desktop: Desktop) -> Session:
    """Open the shared session on demand and return it."""
    with desktop.state_lock:
        desktop.last_used = time.monotonic()
        if desktop.sess is None:
            desktop.open_session()
        return cast(Session, desktop.sess)


def open_session(desktop: Desktop) -> None:
    """Open the remote desktop session and capture streams."""
    Gio = import_module("gi.repository.Gio")
    GLib = import_module("gi.repository.GLib")
    t0 = time.monotonic()
    desktop.gen += 1
    gen = desktop.gen
    mons = desktop.read_layout()
    if not mons:
        raise DesktopError("no monitors reported by Mutter")
    rd = desktop.call(RD, RD_PATH, RD, "CreateSession").unpack()[0]
    subs: list[int] = []
    sess = Session(rd, mons, subs, gen)
    try:
        sid = desktop.call(RD, rd, PROPS, "Get", GLib.Variant("(ss)", (RS, "SessionId"))).unpack()[0]
        opts = {
            "remote-desktop-session-id": GLib.Variant("s", sid),
            "disable-animations": GLib.Variant("b", bool(desktop.cfg.get("disable_animations"))),
        }
        sc = desktop.call(SC, SC_PATH, SC, "CreateSession", GLib.Variant("(a{sv})", (opts,))).unpack()[0]
        sess.sc = sc
        pending = threading.Event()
        nodes: dict[str, int] = {}

        def on_node(
            unused_connection: object,
            unused_sender: object,
            path: str,
            unused_interface: object,
            unused_signal: object,
            params: Any,  # noqa: ANN401 - PyGObject boundary
        ) -> None:
            nodes[path] = params.unpack()[0]
            if len(nodes) >= len(mons):
                pending.set()

        for m in mons:
            m.stream = desktop.call(
                SC,
                sc,
                SC + ".Session",
                "RecordMonitor",
                GLib.Variant("(sa{sv})", (m.connector, {"cursor-mode": GLib.Variant("u", 1)})),
            ).unpack()[0]
            subs.append(
                desktop.bus.signal_subscribe(
                    SC, SC + ".Stream", "PipeWireStreamAdded", m.stream, None, Gio.DBusSignalFlags.NONE, on_node
                )
            )
            try:
                params = desktop.call(
                    SC, m.stream, PROPS, "Get", GLib.Variant("(ss)", (SC + ".Stream", "Parameters"))
                ).unpack()[0]
                if "size" in params:
                    m.w, m.h = params["size"]
                if "position" in params:
                    m.x, m.y = params["position"]
            except GLib.Error:
                pass
        subs.append(
            desktop.bus.signal_subscribe(
                RD, RS, "Closed", rd, None, Gio.DBusSignalFlags.NONE, lambda *a: desktop.on_closed(gen)
            )
        )
        subs.append(
            desktop.bus.signal_subscribe(
                RD, RS, "SelectionOwnerChanged", rd, None, Gio.DBusSignalFlags.NONE, desktop.on_selection_owner
            )
        )
        subs.append(
            desktop.bus.signal_subscribe(
                RD, RS, "SelectionTransfer", rd, None, Gio.DBusSignalFlags.NONE, desktop.on_selection_transfer
            )
        )
        desktop.sel_mimes, desktop.sel_owner_is_us = [], False
        desktop.sel_evt.clear()
        try:
            desktop.call(RD, rd, RS, "EnableClipboard", GLib.Variant("(a{sv})", ({},)))
            sess.clipboard = True
        except GLib.Error as e:
            sess.clipboard = False
            desktop.log(f"clipboard unavailable: {e.message}")
        desktop.call(RD, rd, RS, "Start")
        if not pending.wait(5):
            raise DesktopError("Mutter did not provide the screen streams in time")
        for m in mons:
            m.node = nodes[cast(str, m.stream)]
            desktop.start_capture(m)
        # A static fullscreen window can leave the stream silent.
        deadline = time.monotonic() + 0.3
        for m in mons:
            with m.cond:
                while m.seq == 0 and time.monotonic() < deadline:
                    m.cond.wait(max(0.01, deadline - time.monotonic()))
        for m in mons:
            if m.seq == 0:
                try:
                    desktop.area_grab(m)
                except (DesktopError, GLib.Error):
                    if m.seq == 0:
                        desktop.area_grab(m)
    except Exception:
        desktop.teardown(sess)
        raise
    desktop.sess = sess
    desktop.pointer = None
    desktop.own_clip = None
    # Prime the compositor input device before the first click.
    try:
        for dx in (1.0, -1.0):
            desktop.call(RD, rd, RS, "NotifyPointerMotionRelative", GLib.Variant("(dd)", (dx, 0.0)))
            time.sleep(0.02)
        time.sleep(0.12)
    except GLib.Error:
        pass
    desktop.log(
        f"session opened in {int((time.monotonic() - t0) * 1000)} ms: "
        + ", ".join(f"{m.connector} {m.px_w}x{m.px_h}@{m.x},{m.y}" for m in mons)
    )


def start_capture(desktop: Desktop, m: Monitor) -> None:
    """Attach the monitor sample and conversion pipelines."""
    Gst = gst_module()
    pipe = Gst.parse_launch(
        f"pipewiresrc path={m.node} do-timestamp=true ! video/x-raw ! "
        "appsink name=sink max-buffers=1 drop=true sync=false emit-signals=true"
    )
    sink = pipe.get_by_name("sink")

    def on_sample(s: Any) -> object:  # noqa: ANN401 - PyGObject boundary
        sample = s.emit("pull-sample")
        if sample is not None:
            with m.cond:
                if m.seq == 0:
                    st = sample.get_caps().get_structure(0)
                    m.px_w, m.px_h = st.get_value("width"), st.get_value("height")
                    if m.w:
                        m.scale = round(m.px_w / m.w, 4)
                m.sample, m.t = sample, time.monotonic()
                m.seq += 1
                m.cond.notify_all()
        return Gst.FlowReturn.OK

    sink.connect("new-sample", on_sample)
    conv = Gst.parse_launch(
        "appsrc name=src format=time ! videoconvert ! video/x-raw,format=RGB ! "
        "appsink name=out max-buffers=1 drop=true sync=false"
    )
    m.pipeline, m.converter = pipe, conv
    conv.set_state(Gst.State.PLAYING)
    pipe.set_state(Gst.State.PLAYING)


def area_grab(desktop: Desktop, m: Monitor) -> None:
    """Obtain a first frame through a temporary area stream."""
    Gio = import_module("gi.repository.Gio")
    GLib = import_module("gi.repository.GLib")
    Gst = gst_module()
    sc = desktop.call(SC, SC_PATH, SC, "CreateSession", GLib.Variant("(a{sv})", ({},))).unpack()[0]
    pipe = sub = None
    try:
        stream = desktop.call(
            SC,
            sc,
            SC + ".Session",
            "RecordArea",
            GLib.Variant("(iiiia{sv})", (m.x, m.y, m.w, m.h, {"cursor-mode": GLib.Variant("u", 1)})),
        ).unpack()[0]
        got = threading.Event()
        box: list[int] = []

        def stream_added(
            unused_connection: object,
            unused_sender: object,
            unused_path: object,
            unused_interface: object,
            unused_signal: object,
            params: Any,  # noqa: ANN401 - PyGObject boundary
        ) -> None:
            box.append(params.unpack()[0])
            got.set()

        sub = desktop.bus.signal_subscribe(
            SC,
            SC + ".Stream",
            "PipeWireStreamAdded",
            stream,
            None,
            Gio.DBusSignalFlags.NONE,
            stream_added,
        )
        desktop.call(SC, sc, SC + ".Session", "Start")
        if not got.wait(3):
            raise DesktopError(f"no stream for monitor {m.connector}")
        pipe = Gst.parse_launch(
            f"pipewiresrc path={box[0]} do-timestamp=true ! video/x-raw ! "
            "appsink name=sink max-buffers=1 drop=true sync=false"
        )
        pipe.set_state(Gst.State.PLAYING)
        sample = pipe.get_by_name("sink").emit("try-pull-sample", 3 * Gst.SECOND)
        if sample is None:
            raise DesktopError(f"no frame received from monitor {m.connector}")
        with m.cond:
            if m.seq == 0:
                st = sample.get_caps().get_structure(0)
                m.px_w, m.px_h = st.get_value("width"), st.get_value("height")
                if m.w:
                    m.scale = round(m.px_w / m.w, 4)
                m.sample, m.t = sample, time.monotonic()
                m.seq += 1
                m.cond.notify_all()
    finally:
        if sub is not None:
            desktop.bus.signal_unsubscribe(sub)
        if pipe is not None:
            pipe.set_state(Gst.State.NULL)
        with contextlib.suppress(Exception):
            desktop.call(SC, sc, SC + ".Session", "Stop", timeout=2000)


def teardown(desktop: Desktop, sess: Session) -> None:
    """Release the capture pipelines and compositor session."""
    Gst = gst_module()
    for sub in sess.subs:
        with contextlib.suppress(Exception):
            desktop.bus.signal_unsubscribe(sub)
    for m in sess.mons:
        for p in (m.pipeline, m.converter):
            if p is not None:
                with contextlib.suppress(Exception):
                    p.set_state(Gst.State.NULL)
        m.pipeline = m.converter = m.sample = None
        m.cache = (None, None)
    with contextlib.suppress(Exception):
        desktop.call(RD, sess.rd, RS, "Stop", timeout=2000)


def on_closed(desktop: Desktop, gen: int) -> None:
    """Discard state for a compositor-closed session."""
    with desktop.state_lock:
        if desktop.sess is not None and desktop.sess.gen == gen:
            desktop.log("session closed by the compositor")
            sess, desktop.sess = desktop.sess, None
            desktop.own_clip, desktop.sel_owner_is_us = None, False
            desktop.held_keys, desktop.held_buttons = [], []
            desktop.teardown(sess)


def close(desktop: Desktop, reason: str = "requested") -> bool:
    """Close the session and release held input."""
    with desktop.state_lock:
        if desktop.sess is None:
            return False
        sess, desktop.sess = desktop.sess, None
        desktop.release_held(sess)
        desktop.teardown(sess)
        desktop.own_clip, desktop.sel_owner_is_us = None, False
        desktop.log(f"session closed ({reason})")
        return True


def idle_check(desktop: Desktop) -> None:
    """Close the session after its configured idle timeout."""
    idle = desktop.cfg.get("idle_close_s") or 0
    with desktop.state_lock:
        if desktop.sess is None or idle <= 0:
            return
        now = time.monotonic()
        limit = idle
        if desktop.own_clip is not None and desktop.sel_owner_is_us:
            limit = max(idle, desktop.cfg.get("clipboard_hold_s") or 0)
        if now - desktop.last_used > limit:
            desktop.close(f"idle for {int(now - desktop.last_used)} s")
