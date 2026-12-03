"""GStreamer stream launch, watching and teardown."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from .models import Recording

if TYPE_CHECKING:
    from .state import Recorder

import contextlib
import os
import shutil
import threading
import time
from importlib import import_module

from ..desktop import SC, SC_PATH, DesktopError
from ..desktop_libraries import gst_module
from .lifecycle import finish
from .models import MIN_FREE_BYTES


def launch(recorder: Recorder, rec: Recording, scale: str, chains: list[tuple[str, str]]) -> None:
    """Open a stream and try the encoder chains."""
    Gio = import_module("gi.repository.Gio")
    GLib = import_module("gi.repository.GLib")
    Gst = gst_module()
    d, m = recorder.desktop, rec.monitor
    rec.sc = d.call(SC, SC_PATH, SC, "CreateSession", GLib.Variant("(a{sv})", ({},))).unpack()[0]
    stream = d.call(
        SC,
        rec.sc,
        SC + ".Session",
        "RecordMonitor",
        GLib.Variant("(sa{sv})", (m.connector, {"cursor-mode": GLib.Variant("u", 1)})),
    ).unpack()[0]
    got = threading.Event()
    box: list[int] = []

    def stream_added(
        unused_connection: object,
        unused_sender: object,
        unused_path: object,
        unused_interface: object,
        unused_signal: object,
        params: Any,  # noqa: ANN401 - D-Bus signal
    ) -> None:
        box.append(params.unpack()[0])
        got.set()

    rec.sub = d.bus.signal_subscribe(
        SC,
        SC + ".Stream",
        "PipeWireStreamAdded",
        stream,
        None,
        Gio.DBusSignalFlags.NONE,
        stream_added,
    )
    d.call(SC, rec.sc, SC + ".Session", "Start")
    if not got.wait(4):
        raise DesktopError(f"Mutter did not provide a stream for monitor {m.connector}")
    threads = max(1, min(os.cpu_count() or 1, 8))
    location = rec.path_text.replace("\\", "\\\\").replace('"', '\\"')
    failure: Exception | None = None
    for codec, chain in chains:  # e.g. the graphics card's encoder first, a software one if it fails
        try:
            play(
                rec,
                f"pipewiresrc path={box[0]} do-timestamp=true keepalive-time=1000 resend-last=true ! "
                f"video/x-raw,max-framerate={rec.fps}/1 ! "
                f"videoconvert chroma-mode=none dither=none matrix-mode=output-only "
                f"n-threads={threads} ! {scale}queue max-size-buffers=8 leaky=downstream ! "
                f'{chain} ! filesink location="{location}"',
            )
            rec.codec = codec
            return
        except (DesktopError, GLib.Error) as e:
            failure = e
            recorder.log(f"recording {rec.id}: {codec} could not be used ({e})")
            if rec.pipeline is not None:
                rec.pipeline.set_state(Gst.State.NULL)
                rec.pipeline = None
            rec.frames, rec.first_frame_t, rec.last_frame_t = 0, None, None
    if isinstance(failure, DesktopError):
        raise failure
    raise DesktopError(f"the recording could not start: {failure}")


def play(rec: Recording, description: str) -> None:
    """Start the GStreamer pipeline."""
    Gst = gst_module()
    rec.pipeline = Gst.parse_launch(description)

    def count(unused_pad: object, unused_info: object) -> object:
        now = time.monotonic()
        if rec.first_frame_t is None:
            rec.first_frame_t = now
        rec.last_frame_t = now
        rec.frames += 1
        return Gst.PadProbeReturn.OK

    rec.pipeline.get_by_name("enc").get_static_pad("sink").add_probe(Gst.PadProbeType.BUFFER, count)
    rec.pipeline.set_state(Gst.State.PLAYING)
    change, unused_state, unused_pending = rec.pipeline.get_state(5 * Gst.SECOND)
    if change == Gst.StateChangeReturn.FAILURE:
        msg = rec.pipeline.get_bus().pop_filtered(Gst.MessageType.ERROR)
        raise DesktopError(
            "the recording pipeline did not start" + (f": {msg.parse_error()[0].message}" if msg else "")
        )


def watch_recording(recorder: Recorder, rec: Recording) -> None:
    """Watch one pipeline and finalize it when it ends."""
    Gst = gst_module()
    deadline = rec.t0 + rec.limit_s
    next_disk = 0.0
    reason = "error"
    error: str | None = None
    try:
        bus = rec.pipeline.get_bus()
        while True:
            msg = bus.timed_pop_filtered(100 * Gst.MSECOND, Gst.MessageType.ERROR | Gst.MessageType.EOS)
            now = time.monotonic()
            if msg is not None:
                if msg.type == Gst.MessageType.ERROR:
                    error = msg.parse_error()[0].message
                else:
                    reason = "the screen stream ended"
                break
            if rec.stop_reason:
                reason = rec.stop_reason
            elif now >= deadline:
                reason = "time limit"
            elif now >= next_disk:
                next_disk = now + 3
                try:
                    if shutil.disk_usage(rec.path.parent).free >= MIN_FREE_BYTES:
                        continue
                except OSError:
                    continue
                reason = "disk almost full"
            else:
                continue
            # EOS lets the muxer write duration and seek index.
            rec.pipeline.send_event(Gst.Event.new_eos())
            end = bus.timed_pop_filtered(5 * Gst.SECOND, Gst.MessageType.ERROR | Gst.MessageType.EOS)
            if end is not None and end.type == Gst.MessageType.ERROR:
                error = end.parse_error()[0].message
            break
    except Exception as e:
        error = repr(e)
    finish(recorder, rec, reason, error)


def teardown(recorder: Recorder, rec: Recording) -> None:
    """Stop and release the recording stream."""
    if rec.pipeline is not None:
        Gst = gst_module()
        with contextlib.suppress(Exception):
            rec.pipeline.set_state(Gst.State.NULL)
        rec.pipeline = None
    if rec.sub is not None:
        with contextlib.suppress(Exception):
            recorder.desktop.bus.signal_unsubscribe(rec.sub)
        rec.sub = None
    if rec.sc is not None:
        with contextlib.suppress(Exception):
            recorder.desktop.call(SC, rec.sc, SC + ".Session", "Stop", timeout=2000)
        rec.sc = None
