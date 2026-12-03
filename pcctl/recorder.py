"""Screen recording: a monitor to a WebM (VP8) or MP4 (H.264) file, plus still frames out of a recording.

Each recording has its own Mutter ScreenCast session, independent from the screenshot/input session (which
closes when idle). WebM uses the pipeline of GNOME's own screen recorder (PipeWire -> vp8enc -> webmmux, all
part of the stock desktop); MP4 uses the graphics card's H.264 encoder when there is one (NVIDIA: nvh264enc)
and OpenH264 otherwise. Frames arrive only when the screen changes (at most `fps` per second, at least one per
second), so a still screen costs almost nothing. A recording ends when asked, at its time limit, when the disk
is nearly full or when the compositor takes the stream away; in every case the file is finalised properly.
"""

import os
import shutil
import threading
import time

import gi

gi.require_version("Gst", "1.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf, Gio, GLib, Gst  # noqa: E402

from .desktop import SC, SC_PATH, DesktopError  # noqa: E402

MIN_FREE_BYTES = 300_000_000  # stop (or refuse to start) below this much free space
FORMATS = {"webm": (".webm", ".mkv"), "mp4": (".mp4", ".m4v", ".mov")}  # format -> file extensions
H264_ENCODERS = ("nvenc", "openh264")  # in order of preference


def format_of(path):
    """Container format implied by a file name, or None."""
    low = str(path or "").lower()
    return next((fmt for fmt, exts in FORMATS.items() if low.endswith(exts)), None)


def encoder_chains(fmt, fps, threads, quantizer, h264_qp, limit_s, prefer="auto", available=None):
    """Candidate GStreamer chains (encoder ... muxer) for a format, best first: [(codec label, chain)].
    The encoder element is named `enc`. `available` tells whether an element exists (injectable for tests)."""
    if available is None:
        available = lambda name: Gst.ElementFactory.find(name) is not None  # noqa: E731
    if fmt == "webm":
        return [
            (
                "vp8",
                f"vp8enc name=enc cpu-used=16 max-quantizer={quantizer} deadline=1 threads={threads} "
                f"static-threshold=1000 buffer-size=20000 keyframe-max-dist={fps * 4} ! queue ! webmmux",
            )
        ]
    # The index of an MP4 file is written when the recording ends: reserving room for it at the start and
    # refreshing it every second keeps the file playable even if the daemon is killed half way through.
    mux = (
        f"h264parse ! queue ! mp4mux reserved-max-duration={int((limit_s + 30) * 1e9)} "
        f"reserved-moov-update-period=1000000000 reserved-bytes-per-sec={max(550, fps * 40)}"
    )
    chains = {
        "nvenc": (
            "nvh264enc",
            f"video/x-raw,format=NV12 ! nvh264enc name=enc preset=p4 tune=high-quality "
            f"rc-mode=constqp qp-const={h264_qp} gop-size={fps * 4} bframes=0 ! {mux}",
        ),
        "openh264": (
            "openh264enc",
            f"video/x-raw,format=I420 ! openh264enc name=enc usage-type=screen "
            f"rate-control=off qp-min={h264_qp} qp-max={h264_qp} complexity=low "
            f"multi-thread={threads} gop-size={fps * 4} ! {mux}",
        ),
    }
    order = [prefer] if prefer in chains else list(H264_ENCODERS)
    out = [(f"h264 ({name})", chains[name][1]) for name in order if available(chains[name][0])]
    if not out:
        raise DesktopError("no H.264 encoder is available here (nvh264enc, openh264enc): record to .webm instead")
    return out


MAX_ACTIVE = 4
FINISHED_KEPT = 30


class Recording:
    def __init__(self, rid, monitor, path, fps, limit_s, size, who, client):
        self.id, self.monitor, self.path, self.fps, self.limit_s = rid, monitor, path, fps, limit_s
        self.size = size  # (width, height) of the video
        self.who, self.client = who, client  # agent {"kind", "key"} (or None) and client name that started it
        self.format, self.codec = format_of(path) or "webm", None
        self.started = time.time()
        self.t0 = time.monotonic()
        self.first_frame_t = self.last_frame_t = None
        self.frames = 0
        self.ended = None  # monotonic time at which it stopped
        self.stop_reason = None  # set to ask the watcher thread to end the recording
        self.stopped_by = None  # whoever asked (opaque to this module), None if it ended by itself
        self.reason = None
        self.error = None
        self.pipeline = self.sc = self.sub = None
        self.done = threading.Event()
        # True for the continuous recording a supervised machine keeps of itself (see sandbox/): it does not
        # take the place of an agent's own recording and is not the one meant by "the recording".
        self.watch = False

    def info(self):
        end = self.ended if self.ended is not None else time.monotonic()
        try:
            size = os.path.getsize(self.path)
        except OSError:
            size = 0
        out = {
            "id": self.id,
            "active": self.ended is None,
            "monitor": self.monitor.index,
            "connector": self.monitor.connector,
            "path": self.path,
            "format": self.format,
            "codec": self.codec,
            "fps": self.fps,
            "width": self.size[0],
            "height": self.size[1],
            "started": round(self.started, 3),
            "seconds": round(end - self.t0, 2),
            "limit_s": self.limit_s,
            "frames": self.frames,
            "bytes": size,
        }
        if self.reason:
            out["reason"] = self.reason
        if self.error:
            out["error"] = self.error
        if self.who:
            out["agent"] = self.who.get("key") or self.who.get("kind")
        if self.watch:
            out["watch"] = True
        return out


class Recorder:
    def __init__(self, desktop, cfg, log, on_finish=None):
        self.desktop, self.cfg, self.log = desktop, cfg, log
        self.on_finish = on_finish or (lambda rec: None)
        self.lock = threading.Lock()
        self.active = {}
        self.finished = []
        self.n = 0

    # ------------------------------------------------------------------ settings
    def directory(self):
        d = self.cfg.get("record_dir")
        if d:
            return os.path.expanduser(str(d))
        videos = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_VIDEOS)
        return os.path.join(videos or os.path.join(os.path.expanduser("~"), "Videos"), "pcctl")

    def _path(self, path, monitor, fmt="webm"):
        ext = FORMATS[fmt][0]
        if path:
            path = os.path.abspath(os.path.expanduser(str(path)))
            if format_of(path) is None:
                path += ext
            if os.path.exists(path):
                raise DesktopError(f"{path} already exists; choose another name")
            if not os.path.isdir(os.path.dirname(path)):
                raise DesktopError(f"the folder {os.path.dirname(path)} does not exist")
            return path
        folder = self.directory()
        os.makedirs(folder, exist_ok=True)
        base = os.path.join(folder, f"screen-{time.strftime('%Y%m%d-%H%M%S')}-m{monitor.index}")
        path, i = base + ext, 1
        while os.path.exists(path):
            i += 1
            path = f"{base}-{i}{ext}"
        return path

    # ------------------------------------------------------------------ start
    def start(
        self,
        monitor=None,
        fps=None,
        seconds=None,
        max_side=None,
        path=None,
        who=None,
        client=None,
        format=None,
        watch=False,
    ):
        d = self.desktop
        mons = d.sess["mons"] if d.sess is not None else d.read_layout()
        m = d.choose(mons, monitor) if hasattr(d, "choose") else d.pick(mons, monitor)
        try:
            fps = int(fps) if fps else int(self.cfg.get("record_fps") or 30)
            limit = float(self.cfg.get("record_max_s") or 1800)
            if seconds:
                limit = min(limit, float(seconds))
            max_side = int(max_side) if max_side else int(self.cfg.get("record_max_side") or 0)
            rec_q = max(4, min(int(self.cfg.get("record_quantizer") or 30), 63))
            h264_qp = max(10, min(int(self.cfg.get("record_h264_qp") or 23), 45))
        except (TypeError, ValueError):
            raise DesktopError("fps, seconds and max_side must be numbers") from None
        # The file name decides the format; without one, the request, then the configuration.
        fmt = format_of(path) or str(format or self.cfg.get("record_format") or "webm").lower()
        if fmt not in FORMATS:
            raise DesktopError(f"format must be one of {', '.join(FORMATS)}")
        fps = max(1, min(fps, 60))
        if limit <= 0:
            raise DesktopError("seconds must be positive")
        with self.lock:
            if any(r.monitor.connector == m.connector and r.watch == bool(watch) for r in self.active.values()):
                raise DesktopError(f"monitor {m.index} is already being recorded (see `record status`)")
            if len(self.active) >= MAX_ACTIVE:
                raise DesktopError("too many recordings are running")
            path = self._path(path, m, fmt)
            free = shutil.disk_usage(os.path.dirname(path)).free
            if free < MIN_FREE_BYTES:
                raise DesktopError(f"only {free // 1_000_000} MB free in {os.path.dirname(path)}: not recording")
            info = m.info()
            w, h = info["width"], info["height"]
            scale = ""
            if max_side and max(w, h) > max_side:
                f = max_side / max(w, h)
                w, h = max(2, round(w * f / 2) * 2), max(2, round(h * f / 2) * 2)
                scale = f"videoscale ! video/x-raw,width={w},height={h} ! "
            elif fmt == "mp4" and (w % 2 or h % 2):  # H.264 wants even sides
                w, h = w - w % 2, h - h % 2
                scale = f"videoscale ! video/x-raw,width={w},height={h} ! "
            self.n += 1
            rec = Recording(f"r{self.n}", m, path, fps, limit, (w, h), who, client)
            rec.watch = bool(watch)
            try:
                threads = max(1, min(os.cpu_count() or 1, 8))
                self._launch(
                    rec,
                    scale,
                    encoder_chains(
                        fmt, fps, threads, rec_q, h264_qp, limit, str(self.cfg.get("record_h264_encoder") or "auto")
                    ),
                )
            except Exception:
                self._teardown(rec)
                try:
                    if os.path.exists(path) and os.path.getsize(path) == 0:
                        os.unlink(path)
                except OSError:
                    pass
                raise
            self.active[rec.id] = rec
        threading.Thread(target=self._watch, args=(rec,), daemon=True, name=f"record-{rec.id}").start()
        self.log(f"recording {rec.id} started: monitor {m.connector} {w}x{h} at {fps} fps, {rec.codec} -> {path}")
        return rec.info()

    def _launch(self, rec, scale, chains):
        d, m = self.desktop, rec.monitor
        rec.sc = d._call(SC, SC_PATH, SC, "CreateSession", GLib.Variant("(a{sv})", ({},))).unpack()[0]
        stream = d._call(
            SC,
            rec.sc,
            SC + ".Session",
            "RecordMonitor",
            GLib.Variant("(sa{sv})", (m.connector, {"cursor-mode": GLib.Variant("u", 1)})),
        ).unpack()[0]
        got, box = threading.Event(), []
        rec.sub = d.bus.signal_subscribe(
            SC,
            SC + ".Stream",
            "PipeWireStreamAdded",
            stream,
            None,
            Gio.DBusSignalFlags.NONE,
            lambda _c, _s, _p, _i, _sig, params: (box.append(params.unpack()[0]), got.set()),
        )
        d._call(SC, rec.sc, SC + ".Session", "Start")
        if not got.wait(4):
            raise DesktopError(f"Mutter did not provide a stream for monitor {m.connector}")
        threads = max(1, min(os.cpu_count() or 1, 8))
        location = rec.path.replace("\\", "\\\\").replace('"', '\\"')
        failure = None
        for codec, chain in chains:  # e.g. the graphics card's encoder first, a software one if it fails
            try:
                self._play(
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
                self.log(f"recording {rec.id}: {codec} could not be used ({e})")
                if rec.pipeline is not None:
                    rec.pipeline.set_state(Gst.State.NULL)
                    rec.pipeline = None
                rec.frames, rec.first_frame_t, rec.last_frame_t = 0, None, None
        if isinstance(failure, DesktopError):
            raise failure
        raise DesktopError(f"the recording could not start: {failure}")

    def _play(self, rec, description):
        rec.pipeline = Gst.parse_launch(description)

        def count(_pad, _info):
            now = time.monotonic()
            if rec.first_frame_t is None:
                rec.first_frame_t = now
            rec.last_frame_t = now
            rec.frames += 1
            return Gst.PadProbeReturn.OK

        rec.pipeline.get_by_name("enc").get_static_pad("sink").add_probe(Gst.PadProbeType.BUFFER, count)
        rec.pipeline.set_state(Gst.State.PLAYING)
        change, _state, _pending = rec.pipeline.get_state(5 * Gst.SECOND)
        if change == Gst.StateChangeReturn.FAILURE:
            msg = rec.pipeline.get_bus().pop_filtered(Gst.MessageType.ERROR)
            raise DesktopError(
                "the recording pipeline did not start" + (f": {msg.parse_error()[0].message}" if msg else "")
            )

    # ------------------------------------------------------------------ running
    def _watch(self, rec):
        """One thread per recording: the only reader of its pipeline bus and the only one that ends it."""
        bus = rec.pipeline.get_bus()
        deadline = rec.t0 + rec.limit_s
        next_disk = 0.0
        reason, error = "error", None
        try:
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
                        if shutil.disk_usage(os.path.dirname(rec.path)).free >= MIN_FREE_BYTES:
                            continue
                    except OSError:
                        continue
                    reason = "disk almost full"
                else:
                    continue
                # End of stream through the whole pipeline, so that the muxer writes duration and seek index.
                rec.pipeline.send_event(Gst.Event.new_eos())
                end = bus.timed_pop_filtered(5 * Gst.SECOND, Gst.MessageType.ERROR | Gst.MessageType.EOS)
                if end is not None and end.type == Gst.MessageType.ERROR:
                    error = end.parse_error()[0].message
                break
        except Exception as e:
            error = repr(e)
        self._finish(rec, reason, error)

    def _finish(self, rec, reason, error=None):
        rec.ended = time.monotonic()
        rec.reason, rec.error = reason, error
        self._teardown(rec)
        with self.lock:
            self.active.pop(rec.id, None)
            self.finished.append(rec)
            del self.finished[:-FINISHED_KEPT]
        info = rec.info()
        self.log(
            f"recording {rec.id} stopped ({reason}{': ' + error if error else ''}): {info['seconds']} s, "
            f"{info['frames']} frames, {info['bytes'] // 1000} kB"
        )
        try:
            self.on_finish(rec)
        except Exception as e:
            self.log(f"recording {rec.id}: {e!r}")
        rec.done.set()

    def _teardown(self, rec):
        if rec.pipeline is not None:
            try:
                rec.pipeline.set_state(Gst.State.NULL)
            except Exception:
                pass
            rec.pipeline = None
        if rec.sub is not None:
            try:
                self.desktop.bus.signal_unsubscribe(rec.sub)
            except Exception:
                pass
            rec.sub = None
        if rec.sc is not None:
            try:
                self.desktop._call(SC, rec.sc, SC + ".Session", "Stop", timeout=2000)
            except Exception:
                pass
            rec.sc = None

    # ------------------------------------------------------------------ stop / status
    def find(self, rid=None):
        """The recording meant by `rid` (or the only/most recent one), active or finished. Without an id the
        machine's own continuous recording is never the one meant."""
        with self.lock:
            if rid:
                rec = self.active.get(str(rid)) or next((r for r in self.finished if r.id == str(rid)), None)
                if rec is None:
                    raise DesktopError(f"no recording {rid!r}; " + self._known())
                return rec
            active = [r for r in self.active.values() if not r.watch]
            if len(active) == 1:
                return active[0]
            if len(active) > 1:
                raise DesktopError("several recordings are running, say which `id`: " + ", ".join(r.id for r in active))
            finished = [r for r in self.finished if not r.watch]
            if finished:
                return finished[-1]
            raise DesktopError("no recording is running")

    def _known(self):
        ids = list(self.active) + [r.id for r in self.finished[-5:]]
        return ("known: " + ", ".join(ids)) if ids else "nothing was recorded since the daemon started"

    def stop(self, rid=None, reason="requested", by=None, watch=False):
        rec = self.find(rid)
        if rec.watch and not watch:
            raise DesktopError(f"recording {rec.id} is the machine's own continuous recording, not yours to stop")
        already = rec.ended is not None or rec.stop_reason is not None
        if not already:
            rec.stopped_by = by
            rec.stop_reason = reason
        if not rec.done.wait(12):
            raise DesktopError(f"recording {rec.id} did not stop in time")
        info = rec.info()
        if already:
            info["already_stopped"] = True
        return info

    def stop_all(self, reason):
        with self.lock:
            recs = list(self.active.values())
        for rec in recs:
            rec.stop_reason = rec.stop_reason or reason
        for rec in recs:
            rec.done.wait(8)

    def status(self):
        with self.lock:
            return {
                "active": [r.info() for r in self.active.values()],
                "finished": [r.info() for r in self.finished[-10:]],
                "directory": self.directory(),
            }


# ---------------------------------------------------------------------------------------------- frames
def frames(path, count=6, max_side=768, quality=80):
    """`count` JPEG stills evenly spread over a recording: [{"t": seconds, "width", "height", "data": bytes}].
    Works on any video file GStreamer can decode."""
    Gst.init(None)
    path = os.path.abspath(os.path.expanduser(str(path)))
    if not os.path.isfile(path):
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
        change, _s, _p = pipe.get_state(10 * Gst.SECOND)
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
                GLib.Bytes.new(data), GdkPixbuf.Colorspace.RGB, False, 8, w, h, len(data) // h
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
