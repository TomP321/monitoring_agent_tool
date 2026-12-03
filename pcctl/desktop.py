"""Screen capture, pointer/keyboard injection and clipboard through Mutter's RemoteDesktop/ScreenCast D-Bus API.

This is the same API gnome-remote-desktop uses: no portal prompt, no root, layout-aware key injection.
One session is shared by every client of the daemon; it is opened lazily and closed when idle, so GNOME's
orange "screen is being shared / controlled" indicator is visible exactly while an agent is looking or acting.
"""

import os
import select
import threading
import time

import gi

gi.require_version("Gst", "1.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf, Gio, GLib, Gst  # noqa: E402

from . import keys as K  # noqa: E402


def gsettings(schema):
    """Gio.Settings of a schema, or None when it is not installed: Gio.Settings.new aborts the whole process on
    a missing schema (a machine without GNOME, such as the headless sandbox images), it cannot be caught."""
    source = Gio.SettingsSchemaSource.get_default()
    if source is None or source.lookup(schema, True) is None:
        return None
    return Gio.Settings.new(schema)


RD = "org.gnome.Mutter.RemoteDesktop"
RD_PATH = "/org/gnome/Mutter/RemoteDesktop"
RS = RD + ".Session"
SC = "org.gnome.Mutter.ScreenCast"
SC_PATH = "/org/gnome/Mutter/ScreenCast"
DC = "org.gnome.Mutter.DisplayConfig"
DC_PATH = "/org/gnome/Mutter/DisplayConfig"
PROPS = "org.freedesktop.DBus.Properties"

TEXT_MIMES = ["text/plain;charset=utf-8", "UTF8_STRING", "text/plain", "STRING", "TEXT"]
IMAGE_MIMES = ["image/png", "image/jpeg", "image/bmp"]


class DesktopError(RuntimeError):
    pass


class Monitor:
    def __init__(self, index, connector, name, x, y, w, h, scale, primary):
        self.index, self.connector, self.name = index, connector, name
        self.x, self.y, self.w, self.h, self.scale, self.primary = x, y, w, h, scale, primary
        self.stream = None
        self.node = None
        self.pipeline = None
        self.converter = None
        self.conv_lock = threading.Lock()
        self.cond = threading.Condition()
        self.sample = None
        self.seq = 0
        self.t = 0.0
        self.px_w, self.px_h = 0, 0
        self.cache = (None, None)  # (seq, pixbuf)

    def info(self):
        return {
            "index": self.index,
            "connector": self.connector,
            "name": self.name,
            "x": self.x,
            "y": self.y,
            "width": self.px_w or round(self.w * self.scale),
            "height": self.px_h or round(self.h * self.scale),
            "logical_width": self.w,
            "logical_height": self.h,
            "scale": self.scale,
            "primary": self.primary,
        }


class Desktop:
    def __init__(self, cfg, log):
        Gst.init(None)
        self.cfg, self.log = cfg, log
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        self.state_lock = threading.RLock()
        self.input_lock = threading.RLock()
        self.sess = None
        self.gen = 0
        self.last_used = 0.0
        self.pointer = None  # (monitor index, x, y) last position we set
        self.last_press = None  # (time, monitor, x, y, button) of the last button press
        try:
            ms = gsettings("org.gnome.desktop.peripherals.mouse").get_int("double-click")
        except Exception:
            ms = 400
        self.dclick_s = (ms + 60) / 1000
        self.held_keys, self.held_buttons = [], []
        self.sel_mimes, self.sel_owner_is_us = [], False
        self.own_clip = None  # (data bytes, mimes) while we own the selection
        self.own_clip_since = 0.0
        self.transfer_evt = threading.Event()
        self.sel_evt = threading.Event()
        self.keymap_fn = None  # set by the daemon: (keysym) -> set of layout groups, or None
        self.group_fn = None  # set by the daemon: () -> current layout group index or None
        self.group_count_fn = None  # set by the daemon: () -> number of configured layouts
        self.bus.signal_subscribe(
            DC,
            DC,
            "MonitorsChanged",
            DC_PATH,
            None,
            Gio.DBusSignalFlags.NONE,
            lambda *a: self.close("monitor layout changed"),
        )

    # ------------------------------------------------------------------ D-Bus helpers
    def _call(self, dest, path, iface, method, args=None, timeout=5000, fds=False):
        res, fdl = self.bus.call_with_unix_fd_list_sync(
            dest,
            path,
            iface,
            method,
            args,
            None,
            Gio.DBusCallFlags.NONE,
            timeout,
            Gio.UnixFDList.new() if fds else None,
            None,
        )
        if fds:
            return res, (fdl.steal_fds() if fdl is not None else [])
        return res

    def _rd(self, method, args=None, **kw):
        s = self.sess
        if s is None:
            raise DesktopError("session is not open")
        return self._call(RD, s["rd"], RS, method, args, **kw)

    # ------------------------------------------------------------------ layout
    def read_layout(self):
        state = self._call(DC, DC_PATH, DC, "GetCurrentState").unpack()
        _serial, phys, logical, _props = state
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
        for i, (_np, x, y, conn, scale, primary, transform) in enumerate(mons):
            pw, ph = sizes.get(conn, (0, 0))
            if transform in (1, 3, 5, 7):  # rotated by 90/270 degrees
                pw, ph = ph, pw
            m = Monitor(i, conn, names.get(conn, conn), x, y, round(pw / scale), round(ph / scale), scale, primary)
            out.append(m)
        return out

    # ------------------------------------------------------------------ session lifecycle
    def is_open(self):
        return self.sess is not None

    def ensure_open(self):
        with self.state_lock:
            self.last_used = time.monotonic()
            if self.sess is None:
                self._open()
            return self.sess

    def _open(self):
        t0 = time.monotonic()
        self.gen += 1
        gen = self.gen
        mons = self.read_layout()
        if not mons:
            raise DesktopError("no monitors reported by Mutter")
        rd = self._call(RD, RD_PATH, RD, "CreateSession").unpack()[0]
        subs = []
        sess = {"rd": rd, "mons": mons, "subs": subs, "gen": gen}
        try:
            sid = self._call(RD, rd, PROPS, "Get", GLib.Variant("(ss)", (RS, "SessionId"))).unpack()[0]
            opts = {
                "remote-desktop-session-id": GLib.Variant("s", sid),
                "disable-animations": GLib.Variant("b", bool(self.cfg.get("disable_animations"))),
            }
            sc = self._call(SC, SC_PATH, SC, "CreateSession", GLib.Variant("(a{sv})", (opts,))).unpack()[0]
            sess["sc"] = sc
            pending = threading.Event()
            nodes = {}

            def on_node(_c, _s, path, _i, _sig, params):
                nodes[path] = params.unpack()[0]
                if len(nodes) >= len(mons):
                    pending.set()

            for m in mons:
                m.stream = self._call(
                    SC,
                    sc,
                    SC + ".Session",
                    "RecordMonitor",
                    GLib.Variant("(sa{sv})", (m.connector, {"cursor-mode": GLib.Variant("u", 1)})),
                ).unpack()[0]
                subs.append(
                    self.bus.signal_subscribe(
                        SC, SC + ".Stream", "PipeWireStreamAdded", m.stream, None, Gio.DBusSignalFlags.NONE, on_node
                    )
                )
                try:
                    params = self._call(
                        SC, m.stream, PROPS, "Get", GLib.Variant("(ss)", (SC + ".Stream", "Parameters"))
                    ).unpack()[0]
                    if "size" in params:
                        m.w, m.h = params["size"]
                    if "position" in params:
                        m.x, m.y = params["position"]
                except GLib.Error:
                    pass
            subs.append(
                self.bus.signal_subscribe(
                    RD, RS, "Closed", rd, None, Gio.DBusSignalFlags.NONE, lambda *a: self._on_closed(gen)
                )
            )
            subs.append(
                self.bus.signal_subscribe(
                    RD, RS, "SelectionOwnerChanged", rd, None, Gio.DBusSignalFlags.NONE, self._on_selection_owner
                )
            )
            subs.append(
                self.bus.signal_subscribe(
                    RD, RS, "SelectionTransfer", rd, None, Gio.DBusSignalFlags.NONE, self._on_selection_transfer
                )
            )
            self.sel_mimes, self.sel_owner_is_us = [], False
            self.sel_evt.clear()
            try:
                self._call(RD, rd, RS, "EnableClipboard", GLib.Variant("(a{sv})", ({},)))
                sess["clipboard"] = True
            except GLib.Error as e:
                sess["clipboard"] = False
                self.log(f"clipboard unavailable: {e.message}")
            self._call(RD, rd, RS, "Start")
            if not pending.wait(5):
                raise DesktopError("Mutter did not provide the screen streams in time")
            for m in mons:
                m.node = nodes[m.stream]
                self._start_capture(m)
            # A monitor showing a static full-screen window is scanned out directly and its stream stays
            # silent until something changes there: give streams a moment, then fetch the missing first
            # frame with a one-shot area capture (which always repaints).
            deadline = time.monotonic() + 0.3
            for m in mons:
                with m.cond:
                    while m.seq == 0 and time.monotonic() < deadline:
                        m.cond.wait(max(0.01, deadline - time.monotonic()))
            for m in mons:
                if m.seq == 0:
                    try:
                        self._area_grab(m)
                    except (DesktopError, GLib.Error):
                        if m.seq == 0:
                            self._area_grab(m)
        except Exception:
            self._teardown(sess)
            raise
        self.sess = sess
        self.pointer = None
        self.own_clip = None
        # The first event of the session's virtual pointer makes the compositor switch input device, and the
        # window under the cursor gets a leave/enter pair; a button press landing in that gap is dropped.
        # Get that out of the way now with a no-op wiggle instead of during the caller's first click.
        try:
            for dx in (1.0, -1.0):
                self._call(RD, rd, RS, "NotifyPointerMotionRelative", GLib.Variant("(dd)", (dx, 0.0)))
                time.sleep(0.02)
            time.sleep(0.12)
        except GLib.Error:
            pass
        self.log(
            f"session opened in {int((time.monotonic() - t0) * 1000)} ms: "
            + ", ".join(f"{m.connector} {m.px_w}x{m.px_h}@{m.x},{m.y}" for m in mons)
        )

    def _start_capture(self, m):
        pipe = Gst.parse_launch(
            f"pipewiresrc path={m.node} do-timestamp=true ! video/x-raw ! "
            "appsink name=sink max-buffers=1 drop=true sync=false emit-signals=true"
        )
        sink = pipe.get_by_name("sink")

        def on_sample(s):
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

    def _area_grab(self, m):
        """Capture one frame of a monitor through a short-lived area stream and use it as its first frame."""
        sc = self._call(SC, SC_PATH, SC, "CreateSession", GLib.Variant("(a{sv})", ({},))).unpack()[0]
        pipe = sub = None
        try:
            stream = self._call(
                SC,
                sc,
                SC + ".Session",
                "RecordArea",
                GLib.Variant("(iiiia{sv})", (m.x, m.y, m.w, m.h, {"cursor-mode": GLib.Variant("u", 1)})),
            ).unpack()[0]
            got, box = threading.Event(), []
            sub = self.bus.signal_subscribe(
                SC,
                SC + ".Stream",
                "PipeWireStreamAdded",
                stream,
                None,
                Gio.DBusSignalFlags.NONE,
                lambda _c, _s, _p, _i, _sig, params: (box.append(params.unpack()[0]), got.set()),
            )
            self._call(SC, sc, SC + ".Session", "Start")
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
                self.bus.signal_unsubscribe(sub)
            if pipe is not None:
                pipe.set_state(Gst.State.NULL)
            try:
                self._call(SC, sc, SC + ".Session", "Stop", timeout=2000)
            except Exception:
                pass

    def _teardown(self, sess):
        for sub in sess.get("subs", []):
            try:
                self.bus.signal_unsubscribe(sub)
            except Exception:
                pass
        for m in sess.get("mons", []):
            for p in (m.pipeline, m.converter):
                if p is not None:
                    try:
                        p.set_state(Gst.State.NULL)
                    except Exception:
                        pass
            m.pipeline = m.converter = m.sample = None
            m.cache = (None, None)
        try:
            self._call(RD, sess["rd"], RS, "Stop", timeout=2000)
        except Exception:
            pass

    def _on_closed(self, gen):
        with self.state_lock:
            if self.sess is not None and self.sess["gen"] == gen:
                self.log("session closed by the compositor")
                sess, self.sess = self.sess, None
                self.own_clip, self.sel_owner_is_us = None, False
                self.held_keys, self.held_buttons = [], []
                self._teardown(sess)

    def close(self, reason="requested"):
        with self.state_lock:
            if self.sess is None:
                return False
            sess, self.sess = self.sess, None
            self._release_all(sess)
            self._teardown(sess)
            self.own_clip, self.sel_owner_is_us = None, False
            self.log(f"session closed ({reason})")
            return True

    def idle_check(self):
        """Called periodically by the daemon: close the session when nobody used it for a while."""
        idle = self.cfg.get("idle_close_s") or 0
        with self.state_lock:
            if self.sess is None or idle <= 0:
                return
            now = time.monotonic()
            limit = idle
            if self.own_clip is not None and self.sel_owner_is_us:
                limit = max(idle, self.cfg.get("clipboard_hold_s") or 0)
            if now - self.last_used > limit:
                self.close(f"idle for {int(now - self.last_used)} s")

    def monitors(self):
        s = self.sess
        mons = s["mons"] if s else self.read_layout()
        return [m.info() for m in mons]

    def choose(self, mons, sel=None):
        """The monitor meant by `sel`; when none is named, the one set aside for agents (`default_monitor` in the
        configuration: an index or a connector), or the primary one if that does not exist."""
        if sel not in (None, ""):
            return self.pick(mons, sel)
        want = self.cfg.get("default_monitor")
        try:
            return self.pick(mons, want) if want not in (None, "") else mons[0]
        except (DesktopError, ValueError, TypeError):
            return mons[0]

    def monitor(self, sel=None):
        return self.choose(self.ensure_open()["mons"], sel)

    @staticmethod
    def pick(mons, sel=None):
        """The monitor meant by an index, a connector or a display name (none named: the primary one; see
        `choose` for the monitor agents get by default)."""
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

    def monitor_at(self, gx, gy):
        """Monitor containing a global (logical desktop) coordinate, plus the coordinate in its pixels."""
        s = self.ensure_open()
        best = None
        for m in s["mons"]:
            if m.x <= gx < m.x + m.w and m.y <= gy < m.y + m.h:
                best = m
                break
        if best is None:
            best = min(
                s["mons"],
                key=lambda m: max(m.x - gx, 0, gx - (m.x + m.w - 1)) ** 2 + max(m.y - gy, 0, gy - (m.y + m.h - 1)) ** 2,
            )
        return best, (gx - best.x) * best.scale, (gy - best.y) * best.scale

    # ------------------------------------------------------------------ capture
    def wait_stable(self, m, settle_ms=None, quiet_ms=None, max_ms=None):
        """Sleep settle_ms, then until the monitor produced no new frame for quiet_ms (bounded by max_ms)."""
        settle = (self.cfg["settle_ms"] if settle_ms is None else settle_ms) / 1000
        quiet = (self.cfg["quiet_ms"] if quiet_ms is None else quiet_ms) / 1000
        limit = max((self.cfg["stable_max_ms"] if max_ms is None else max_ms) / 1000, settle)
        start = time.monotonic()
        if settle > 0:
            time.sleep(settle)
        with m.cond:
            while True:
                now = time.monotonic()
                if now - start >= limit:
                    return False
                since = now - m.t
                if since >= quiet:
                    return True
                m.cond.wait(min(quiet - since, limit - (now - start)) + 0.005)

    def grab(self, m):
        """Latest frame of a monitor as an RGB pixbuf (+ frame sequence number and age in seconds)."""
        with m.cond:
            sample, seq, t = m.sample, m.seq, m.t
        if sample is None:
            raise DesktopError(f"no frame available for monitor {m.connector}")
        with m.conv_lock:
            if m.cache[0] == seq:
                return m.cache[1], seq, time.monotonic() - t
            conv = m.converter
            if conv is None:
                raise DesktopError("capture pipeline is gone")
            conv.get_by_name("src").emit("push-sample", sample)
            out = conv.get_by_name("out").emit("try-pull-sample", 3 * Gst.SECOND)
            if out is None:
                raise DesktopError("frame conversion timed out")
            st = out.get_caps().get_structure(0)
            w, h = st.get_value("width"), st.get_value("height")
            buf = out.get_buffer()
            ok, mi = buf.map(Gst.MapFlags.READ)
            if not ok:
                raise DesktopError("cannot map frame")
            try:
                data = mi.data
            finally:
                buf.unmap(mi)
            stride = len(data) // h
            pb = GdkPixbuf.Pixbuf.new_from_bytes(GLib.Bytes.new(data), GdkPixbuf.Colorspace.RGB, False, 8, w, h, stride)
            m.cache = (seq, pb)
            return pb, seq, time.monotonic() - t

    def screenshot(self, monitor=None, region=None, max_side=None, max_pixels=None, fmt="auto", scale=None, wait=None):
        """Capture a monitor (or a pixel region of it), downscale to the model-friendly limits and encode.

        Returns a dict with the encoded bytes and the exact mapping between image pixels and monitor pixels.
        """
        m = self.monitor(monitor)
        if wait is not None:  # {} means "wait with the default timings"
            self.wait_stable(m, wait.get("settle_ms"), wait.get("quiet_ms"), wait.get("max_ms"))
        self.last_used = time.monotonic()
        pb, seq, age = self.grab(m)
        W, H = pb.get_width(), pb.get_height()
        if region:
            rx, ry, rw, rh = [int(round(v)) for v in region]
            rx, ry = max(0, min(rx, W - 1)), max(0, min(ry, H - 1))
            rw, rh = max(1, min(rw, W - rx)), max(1, min(rh, H - ry))
        else:
            rx, ry, rw, rh = 0, 0, W, H
        if (rx, ry, rw, rh) != (0, 0, W, H):
            pb = pb.new_subpixbuf(rx, ry, rw, rh)
        max_side = self.cfg["max_side"] if max_side is None else max_side
        max_pixels = self.cfg["max_pixels"] if max_pixels is None else max_pixels
        if scale:
            f = float(scale)
        else:
            f = 1.0
            if max_side and max(rw, rh) > max_side:
                f = min(f, max_side / max(rw, rh))
            if max_pixels and rw * rh * f * f > max_pixels:
                f = min(f, (max_pixels / (rw * rh)) ** 0.5)
        ow, oh = max(1, round(rw * f)), max(1, round(rh * f))
        if (ow, oh) != (rw, rh):
            interp = GdkPixbuf.InterpType.BILINEAR if f < 1 else GdkPixbuf.InterpType.NEAREST
            pb = pb.scale_simple(ow, oh, interp)
        data, mime = self.encode(pb, fmt)
        return {
            "data": data,
            "mime": mime,
            "width": ow,
            "height": oh,
            "monitor": m.index,
            "connector": m.connector,
            "region": [rx, ry, rw, rh],
            "sx": rw / ow,
            "sy": rh / oh,
            "monitor_size": [W, H],
            "seq": seq,
            "age_ms": int(age * 1000),
        }

    def encode(self, pb, fmt="auto"):
        fmt = (fmt or "auto").lower()
        if fmt in ("png", "auto"):
            ok, data = pb.save_to_bufferv("png", ["compression"], ["4"])
            if not ok:
                raise DesktopError("PNG encoding failed")
            if fmt == "png" or len(data) <= self.cfg["png_max_bytes"]:
                return data, "image/png"
        ok, data = pb.save_to_bufferv("jpeg", ["quality"], [str(int(self.cfg["jpeg_quality"]))])
        if not ok:
            raise DesktopError("JPEG encoding failed")
        return data, "image/jpeg"

    # ------------------------------------------------------------------ input primitives
    def _retry(self, fn):
        """Run an injection call; if the session died underneath us, reopen once and retry."""
        try:
            self.ensure_open()
            return fn()
        except GLib.Error as e:
            self.log(f"input call failed ({e.message}); reopening session")
            self.close("error")
            self.ensure_open()
            return fn()

    def _abs(self, m, x, y):
        x = min(max(float(x), 0.0), (m.px_w or 1) - 1)
        y = min(max(float(y), 0.0), (m.px_h or 1) - 1)
        self._rd("NotifyPointerMotionAbsolute", GLib.Variant("(sdd)", (m.stream, x, y)))
        self.pointer = (m.index, x, y)

    def _mon(self, idx):
        return self.sess["mons"][idx]

    def move(self, monitor, x, y, smooth=False, duration_ms=150, start=None):
        """Put the pointer at (x, y) of a monitor. With `smooth` it glides there in `duration_ms` along a straight
        line, eased at both ends, about 120 positions a second, so that a person can follow it; the path may
        cross from one monitor to the next. `start` = (monitor index, x, y): where the pointer is now, when it
        is known better than from our own last move (the user may have moved the mouse)."""

        def go():
            m = self.monitor(monitor)
            origin = start or self.pointer
            if smooth and duration_ms and duration_ms > 0 and origin:
                mons = self.sess["mons"]
                m0 = next((mm for mm in mons if mm.index == origin[0]), m)
                gx0, gy0 = m0.x + origin[1] / m0.scale, m0.y + origin[2] / m0.scale  # desktop coordinates
                gx1, gy1 = m.x + x / m.scale, m.y + y / m.scale
                steps = max(2, min(3000, int(duration_ms / 8)))
                t0 = time.monotonic()
                for i in range(1, steps):
                    k = i / steps
                    k = k * k * (3 - 2 * k)
                    at, px, py = self.monitor_at(gx0 + (gx1 - gx0) * k, gy0 + (gy1 - gy0) * k)
                    self._abs(at, px, py)
                    wait = t0 + duration_ms / 1000 * i / steps - time.monotonic()
                    if wait > 0:
                        time.sleep(wait)
            self._abs(m, x, y)

        self._retry(go)

    def _press_gap(self, m, x, y, code):
        """Toolkits count clicks by time and distance: a press that follows a press somewhere else within the
        double-click time is swallowed as "end of the previous click sequence" and the next multi-click is
        miscounted. Humans cannot click that fast in two places; we can, so wait out the remainder."""
        last, now = self.last_press, time.monotonic()
        if last is not None:
            lt, lm, lx, ly, lcode = last
            same = lm == m.index and lcode == code and abs(lx - x) <= 3 and abs(ly - y) <= 3
            left = self.dclick_s - (now - lt)
            if not same and left > 0:
                time.sleep(left)
        self.last_press = (time.monotonic(), m.index, x, y, code)

    def _button(self, code, state):
        self._rd("NotifyPointerButton", GLib.Variant("(ib)", (code, state)))
        if state:
            self.held_buttons.append(code)
        elif code in self.held_buttons:
            self.held_buttons.remove(code)

    def _keysym(self, keysym, state):
        self._rd("NotifyKeyboardKeysym", GLib.Variant("(ub)", (keysym, state)))
        if state:
            self.held_keys.append(keysym)
        elif keysym in self.held_keys:
            self.held_keys.remove(keysym)

    def _release_all(self, sess=None):
        """Never leave a key or button logically pressed (a stuck Ctrl would wreck the user's session)."""
        for code in list(self.held_buttons):
            try:
                self._call(
                    RD,
                    (sess or self.sess)["rd"],
                    RS,
                    "NotifyPointerButton",
                    GLib.Variant("(ib)", (code, False)),
                    timeout=1000,
                )
            except Exception:
                pass
        for ks in reversed(list(self.held_keys)):
            try:
                self._call(
                    RD,
                    (sess or self.sess)["rd"],
                    RS,
                    "NotifyKeyboardKeysym",
                    GLib.Variant("(ub)", (ks, False)),
                    timeout=1000,
                )
            except Exception:
                pass
        self.held_buttons, self.held_keys = [], []

    def _mods(self, mods):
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

    def click(self, monitor, x, y, button="left", count=1, mods=None, hold_ms=40):
        code = self._button_code(button)
        modsyms = self._mods(mods)

        def go():
            m = self.monitor(monitor)
            self._abs(m, x, y)
            time.sleep(0.05)
            for ks in modsyms:
                self._keysym(ks, True)
            if modsyms:
                time.sleep(0.02)
            try:
                for i in range(max(1, int(count))):
                    if i:
                        time.sleep(0.07)
                    else:
                        self._press_gap(m, x, y, code)
                    self.last_press = (time.monotonic(), m.index, x, y, code)
                    self._button(code, True)
                    time.sleep(hold_ms / 1000)
                    self._button(code, False)
            finally:
                for ks in reversed(modsyms):
                    self._keysym(ks, False)

        self._guarded(go)

    def _button_code(self, button):
        if isinstance(button, int):
            return button
        try:
            return K.BUTTONS[str(button).lower()]
        except KeyError:
            raise DesktopError(f"unknown mouse button {button!r} (left, right, middle, back, forward)") from None

    def _guarded(self, go):
        with self.input_lock:
            try:
                self._retry(go)
            finally:
                if self.sess is not None and (self.held_keys or self.held_buttons):
                    self._release_all()
                self.last_used = time.monotonic()

    def drag(self, monitor, path, button="left", duration_ms=500, mods=None):
        if len(path) < 2:
            raise DesktopError("drag needs at least two points")
        code = self._button_code(button)
        modsyms = self._mods(mods)

        def go():
            m = self.monitor(monitor)
            self._abs(m, *path[0])
            time.sleep(0.05)
            for ks in modsyms:
                self._keysym(ks, True)
            self._press_gap(m, path[0][0], path[0][1], code)
            self._button(code, True)
            time.sleep(0.09)
            try:
                segs = len(path) - 1
                per = max(duration_ms / segs, 40)
                for (x0, y0), (x1, y1) in zip(path, path[1:]):
                    steps = max(4, min(120, int(per / 8)))
                    for i in range(1, steps + 1):
                        k = i / steps
                        self._abs(m, x0 + (x1 - x0) * k, y0 + (y1 - y0) * k)
                        time.sleep(per / 1000 / steps)
                time.sleep(0.09)
            finally:
                self._button(code, False)
                for ks in reversed(modsyms):
                    self._keysym(ks, False)

        self._guarded(go)

    def scroll(self, monitor=None, x=None, y=None, dx=0, dy=0, mods=None):
        modsyms = self._mods(mods)

        def go():
            if x is not None and y is not None:
                self._abs(self.monitor(monitor), x, y)
                time.sleep(0.03)
            for ks in modsyms:
                self._keysym(ks, True)
            try:
                for axis, amount in ((0, dy), (1, dx)):
                    steps = int(round(amount))
                    step = 1 if steps > 0 else -1
                    for _ in range(abs(steps)):
                        self._rd("NotifyPointerAxisDiscrete", GLib.Variant("(ui)", (axis, step)))
                        time.sleep(0.012)
            finally:
                for ks in reversed(modsyms):
                    self._keysym(ks, False)

        self._guarded(go)

    def button(self, button, state):
        self._guarded_raw(lambda: self._button(self._button_code(button), bool(state)))

    def key_state(self, key, state):
        _canon, ks = K.name_keysym(key)
        self._guarded_raw(lambda: self._keysym(ks, bool(state)))

    def _guarded_raw(self, go):
        """Low-level press/release that intentionally may leave things held across calls."""
        with self.input_lock:
            self._retry(go)
            self.last_used = time.monotonic()

    def release_all(self):
        with self.input_lock:
            if self.sess is not None:
                self._release_all()

    def key(self, keys, repeat=1, hold_ms=0):
        seq = K.parse_sequence(keys)
        delay = max(self.cfg["key_delay_ms"], 1) / 1000

        def go():
            for _ in range(max(1, int(repeat))):
                for mods, (_name, ks) in seq:
                    try:
                        for _mn, mks in mods:
                            self._keysym(mks, True)
                            time.sleep(delay)
                        self._keysym(ks, True)
                        time.sleep(max(delay, hold_ms / 1000))
                        self._keysym(ks, False)
                    finally:
                        for _mn, mks in reversed(mods):
                            self._keysym(mks, False)
                    time.sleep(delay * 2)

        self._guarded(go)

    # ------------------------------------------------------------------ text
    def _typable(self, ch):
        ks = K.char_keysym(ch)
        if ch in "\n\r\t":
            return ks
        if self.keymap_fn is None:
            return ks if ord(ch) < 0x100 else None
        groups = self.keymap_fn(ks)
        if groups is None:
            return ks if ord(ch) < 0x100 else None
        cur = self.group_fn() if self.group_fn else 0
        if cur is None:
            # Active layout unknown: only trust key events for characters every configured layout can
            # produce (Mutter resolves the keysym in whichever layout is active); paste the rest.
            n = self.group_count_fn() if self.group_count_fn else 1
            return ks if all(g in groups for g in range(n)) else None
        return ks if cur in groups else None

    def type_text(self, text, delay_ms=None, paste=False, paste_keys="ctrl+v"):
        """Type text with real key events in the active layout; characters the layout cannot produce
        (emoji, other scripts) go through the clipboard + paste_keys. Returns how the text was delivered."""
        delay = (self.cfg["key_delay_ms"] if delay_ms is None else delay_ms) / 1000
        stats = {"typed": 0, "pasted": 0}
        if paste:
            segments = [(False, text)] if text else []
        else:
            segments = []
            for ch in text.replace("\r\n", "\n"):
                ks = self._typable(ch)
                if ks is None:
                    if segments and segments[-1][0] is False:
                        segments[-1] = (False, segments[-1][1] + ch)
                    else:
                        segments.append((False, ch))
                else:
                    segments.append((True, ks))

        def go():
            for typable, val in segments:
                if typable:
                    self._keysym(val, True)
                    time.sleep(delay)
                    self._keysym(val, False)
                    time.sleep(delay)
                    stats["typed"] += 1
                else:
                    self._paste(val, paste_keys)
                    stats["pasted"] += len(val)

        self._guarded(go)
        return stats

    def _paste(self, text, paste_keys):
        if not self.sess.get("clipboard"):
            raise DesktopError("cannot paste: clipboard integration is unavailable in this session")
        self.clipboard_set(text)
        self.transfer_evt.clear()
        time.sleep(0.06)
        mods, (_n, ks) = K.parse_combo(paste_keys)
        try:
            for _mn, mks in mods:
                self._keysym(mks, True)
            time.sleep(0.01)
            self._keysym(ks, True)
            time.sleep(0.02)
            self._keysym(ks, False)
        finally:
            for _mn, mks in reversed(mods):
                self._keysym(mks, False)
        if not self.transfer_evt.wait(1.5):
            self.log("paste: the focused application did not request the clipboard")
        time.sleep(0.12)

    # ------------------------------------------------------------------ clipboard
    def _on_selection_owner(self, _c, _s, _p, _i, _sig, params):
        opts = params.unpack()[0]
        mimes = opts.get("mime-types") or []
        if isinstance(mimes, tuple):
            mimes = mimes[0] if mimes else []
        self.sel_mimes = list(mimes)
        self.sel_owner_is_us = bool(opts.get("session-is-owner"))
        if not self.sel_owner_is_us:
            self.own_clip = None
        self.sel_evt.set()

    def _on_selection_transfer(self, _c, _s, _p, _i, _sig, params):
        mime, serial = params.unpack()
        clip = self.own_clip
        threading.Thread(target=self._serve_transfer, args=(mime, serial, clip), daemon=True).start()

    def _serve_transfer(self, mime, serial, clip):
        ok = False
        try:
            _res, fds = self._rd("SelectionWrite", GLib.Variant("(u)", (serial,)), fds=True)
            if fds:
                fd = fds[0]
                try:
                    if clip is not None:
                        view = memoryview(clip[0])
                        while view:
                            view = view[os.write(fd, view[:65536]) :]
                        ok = True
                finally:
                    os.close(fd)
                    for extra in fds[1:]:
                        os.close(extra)
        except Exception as e:
            self.log(f"clipboard transfer failed: {e}")
        try:
            self._rd("SelectionWriteDone", GLib.Variant("(ub)", (serial, ok)))
        except Exception:
            pass
        self.transfer_evt.set()

    def _set_selection(self, mimes):
        self._rd("SetSelection", GLib.Variant("(a{sv})", ({"mime-types": GLib.Variant("as", mimes)},)))

    def clipboard_set(self, text):
        self.ensure_open()
        if not self.sess.get("clipboard"):
            raise DesktopError("clipboard integration is unavailable")
        data = text.encode("utf-8")
        self.own_clip = (data, list(TEXT_MIMES))
        self.own_clip_since = time.monotonic()
        self.sel_owner_is_us = True
        self._set_selection(self.own_clip[1])
        self.last_used = time.monotonic()
        return len(data)

    def clipboard_get(self, want_image=True):
        """Current clipboard content: {'text': ...} or {'image': bytes, 'mime': ...} or {} when empty."""
        fresh = self.sess is None
        self.ensure_open()
        if not self.sess.get("clipboard"):
            raise DesktopError("clipboard integration is unavailable")
        if fresh:
            self.sel_evt.wait(0.4)  # the current owner is announced right after the session starts
        if self.sel_owner_is_us and self.own_clip is not None:
            return {"text": self.own_clip[0].decode("utf-8", "replace"), "mimes": self.own_clip[1]}
        mimes = list(self.sel_mimes)
        mime = next((t for t in TEXT_MIMES if t in mimes), None)
        is_text = mime is not None
        if mime is None and want_image:
            mime = next((t for t in IMAGE_MIMES if t in mimes), None)
        if mime is None:
            return {"mimes": mimes}
        _res, fds = self._rd("SelectionRead", GLib.Variant("(s)", (mime,)), fds=True)
        if not fds:
            return {"mimes": mimes}
        fd = fds[0]
        chunks, total, deadline = [], 0, time.monotonic() + 4
        try:
            while total < 32 * 1024 * 1024:
                left = deadline - time.monotonic()
                if left <= 0 or not select.select([fd], [], [], left)[0]:
                    break
                chunk = os.read(fd, 1 << 16)
                if not chunk:
                    break
                chunks.append(chunk)
                total += len(chunk)
        finally:
            for f in fds:
                os.close(f)
        data = b"".join(chunks)
        if is_text:
            return {"text": data.decode("utf-8", "replace"), "mimes": mimes}
        return {"image": data, "mime": mime, "mimes": mimes}
