"""Stable-frame capture, cropping, scaling and encoding."""

from __future__ import annotations

import time
from importlib import import_module
from typing import TYPE_CHECKING, Any, cast

from ..desktop_libraries import gst_module, pixbuf_module
from .models import (
    DesktopError,
    Monitor,
    Selector,
    Wire,
)

if TYPE_CHECKING:
    from .state import Desktop


def wait_stable(
    desktop: Desktop,
    m: Monitor,
    settle_ms: float | None = None,
    quiet_ms: float | None = None,
    max_ms: float | None = None,
) -> bool:
    """Wait for a settled frame within the configured limit."""
    settle = (desktop.cfg["settle_ms"] if settle_ms is None else settle_ms) / 1000
    quiet = (desktop.cfg["quiet_ms"] if quiet_ms is None else quiet_ms) / 1000
    limit = max((desktop.cfg["stable_max_ms"] if max_ms is None else max_ms) / 1000, settle)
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


def grab(desktop: Desktop, m: Monitor) -> tuple[Any, int, float]:
    """Return the latest RGB frame, sequence number and age."""
    GLib = import_module("gi.repository.GLib")
    Gst = gst_module()
    GdkPixbuf = pixbuf_module()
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
        pb = GdkPixbuf.Pixbuf.new_from_bytes(GLib.Bytes.new(data), GdkPixbuf.Colorspace.RGB, False, 8, w, h, stride)  # noqa: FBT003 - PyGObject boundary
        m.cache = (seq, pb)
        return pb, seq, time.monotonic() - t


def screenshot(
    desktop: Desktop,
    monitor: Selector = None,
    region: list[float] | None = None,
    max_side: int | None = None,
    max_pixels: int | None = None,
    fmt: str = "auto",
    scale: float | None = None,
    wait: Wire | None = None,
) -> Wire:
    """Crop, scale and encode a monitor image."""
    GdkPixbuf = pixbuf_module()
    m = desktop.monitor(monitor)
    if wait is not None:  # {} means "wait with the default timings"
        desktop.wait_stable(m, wait.get("settle_ms"), wait.get("quiet_ms"), wait.get("max_ms"))
    desktop.last_used = time.monotonic()
    pb, seq, age = desktop.grab(m)
    W, H = pb.get_width(), pb.get_height()
    if region:
        rx, ry, rw, rh = [round(v) for v in region]
        rx, ry = max(0, min(rx, W - 1)), max(0, min(ry, H - 1))
        rw, rh = max(1, min(rw, W - rx)), max(1, min(rh, H - ry))
    else:
        rx, ry, rw, rh = 0, 0, W, H
    if (rx, ry, rw, rh) != (0, 0, W, H):
        pb = pb.new_subpixbuf(rx, ry, rw, rh)
    max_side = desktop.cfg["max_side"] if max_side is None else max_side
    max_pixels = desktop.cfg["max_pixels"] if max_pixels is None else max_pixels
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
    data, mime = desktop.encode(pb, fmt)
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


def encode(desktop: Desktop, pb: Any, fmt: str = "auto") -> tuple[bytes, str]:  # noqa: ANN401 - PyGObject boundary
    """Encode a pixbuf in the requested image format."""
    fmt = (fmt or "auto").lower()
    if fmt in ("png", "auto"):
        ok, data = pb.save_to_bufferv("png", ["compression"], ["4"])
        if not ok:
            raise DesktopError("PNG encoding failed")
        if fmt == "png" or len(data) <= desktop.cfg["png_max_bytes"]:
            return cast(bytes, data), "image/png"
    ok, data = pb.save_to_bufferv("jpeg", ["quality"], [str(int(desktop.cfg["jpeg_quality"]))])
    if not ok:
        raise DesktopError("JPEG encoding failed")
    return cast(bytes, data), "image/jpeg"
