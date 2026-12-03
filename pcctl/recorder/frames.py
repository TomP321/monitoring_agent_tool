"""Decode recording stills without opening a desktop session."""

from importlib import import_module
from pathlib import Path

from ..desktop import DesktopError
from ..desktop_libraries import gst_module, pixbuf_module
from .models import Wire
from .paths import absolute_path


def frames(path: str | Path, count: int = 6, max_side: int = 768, quality: int = 80) -> Wire:
    """Decode evenly spaced JPEG stills from a recording."""
    GLib = import_module("gi.repository.GLib")
    Gst = gst_module()
    GdkPixbuf = pixbuf_module()
    Gst.init(None)
    path = absolute_path(path)
    if not Path(path).is_file():
        raise DesktopError(f"no such file: {path}")
    count = max(1, min(int(count), 24))
    pipe = Gst.parse_launch(
        "filesrc name=src ! decodebin ! videoconvert ! video/x-raw,format=RGB ! "
        "appsink name=out sync=false max-buffers=1"
    )
    pipe.get_by_name("src").set_property("location", path)
    sink = pipe.get_by_name("out")
    try:
        pipe.set_state(Gst.State.PAUSED)
        change, unused_state, unused_pending = pipe.get_state(10 * Gst.SECOND)
        if change != Gst.StateChangeReturn.SUCCESS:
            msg = pipe.get_bus().pop_filtered(Gst.MessageType.ERROR)
            raise DesktopError(f"cannot read {path} as a video" + (f": {msg.parse_error()[0].message}" if msg else ""))
        ok, duration = pipe.query_duration(Gst.Format.TIME)
        duration = duration if ok and duration > 0 else 0
        out = []
        for i in range(count):
            t = int(duration * (i + 0.5) / count) if duration else 0
            if i and not duration:
                break  # an unfinished file has no duration: only its first frame
            if not pipe.seek_simple(Gst.Format.TIME, Gst.SeekFlags.FLUSH | Gst.SeekFlags.ACCURATE, t):
                continue
            pipe.get_state(10 * Gst.SECOND)
            sample = sink.emit("try-pull-preroll", 5 * Gst.SECOND)
            if sample is None:
                continue
            st = sample.get_caps().get_structure(0)
            w, h = st.get_value("width"), st.get_value("height")
            buf = sample.get_buffer()
            okm, mi = buf.map(Gst.MapFlags.READ)
            if not okm:
                continue
            try:
                data = bytes(mi.data)
            finally:
                buf.unmap(mi)
            pb = GdkPixbuf.Pixbuf.new_from_bytes(
                GLib.Bytes.new(data),
                GdkPixbuf.Colorspace.RGB,
                False,  # noqa: FBT003 - pixbuf API
                8,
                w,
                h,
                len(data) // h,
            )
            if max_side and max(w, h) > max_side:
                f = max_side / max(w, h)
                pb = pb.scale_simple(max(1, round(w * f)), max(1, round(h * f)), GdkPixbuf.InterpType.BILINEAR)
            okj, jpeg = pb.save_to_bufferv("jpeg", ["quality"], [str(int(quality))])
            if okj:
                stamp = buf.pts / Gst.SECOND if buf.pts != Gst.CLOCK_TIME_NONE else t / Gst.SECOND
                out.append({"t": round(stamp, 2), "width": pb.get_width(), "height": pb.get_height(), "data": jpeg})
        if not out:
            raise DesktopError(f"no frame could be decoded from {path}")
        return {"path": path, "duration": round(duration / Gst.SECOND, 2), "frames": out}
    finally:
        pipe.set_state(Gst.State.NULL)
