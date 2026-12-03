"""Recording start, completion and lookup."""

from __future__ import annotations

from typing import TYPE_CHECKING

from .models import Recording, Wire

if TYPE_CHECKING:
    from .state import Recorder

import os
import shutil
import threading
import time
from pathlib import Path

from ..desktop import DesktopError
from .encoders import FORMATS, encoder_chains, format_of
from .models import FINISHED_KEPT, MAX_ACTIVE, MIN_FREE_BYTES
from .paths import directory, recording_path


def start(
    recorder: Recorder,
    monitor: int | str | None = None,
    fps: int | None = None,
    seconds: float | None = None,
    max_side: int | None = None,
    path: str | None = None,
    who: Wire | None = None,
    client: str | None = None,
    format: str | None = None,
    *,
    watch: bool = False,
) -> Wire:
    """Start one recording and its watcher."""
    d = recorder.desktop
    mons = d.sess.mons if d.sess is not None else d.read_layout()
    m = d.choose(mons, monitor) if hasattr(d, "choose") else d.pick(mons, monitor)
    try:
        fps = int(fps) if fps else int(recorder.cfg.get("record_fps") or 30)
        limit = float(recorder.cfg.get("record_max_s") or 1800)
        if seconds:
            limit = min(limit, float(seconds))
        max_side = int(max_side) if max_side else int(recorder.cfg.get("record_max_side") or 0)
        rec_q = max(4, min(int(recorder.cfg.get("record_quantizer") or 30), 63))
        h264_qp = max(10, min(int(recorder.cfg.get("record_h264_qp") or 23), 45))
    except (TypeError, ValueError):
        raise DesktopError("fps, seconds and max_side must be numbers") from None
    # The file name decides the format; without one, the request, then the configuration.
    fmt = format_of(path) or str(format or recorder.cfg.get("record_format") or "webm").lower()
    if fmt not in FORMATS:
        raise DesktopError(f"format must be one of {', '.join(FORMATS)}")
    fps = max(1, min(fps, 60))
    if limit <= 0:
        raise DesktopError("seconds must be positive")
    with recorder.lock:
        if any(r.monitor.connector == m.connector and r.watch == bool(watch) for r in recorder.active.values()):
            raise DesktopError(f"monitor {m.index} is already being recorded (see `record status`)")
        if len(recorder.active) >= MAX_ACTIVE:
            raise DesktopError("too many recordings are running")
        path = recording_path(recorder, path, m, fmt)
        free = shutil.disk_usage(Path(path).parent).free
        if free < MIN_FREE_BYTES:
            raise DesktopError(f"only {free // 1_000_000} MB free in {Path(path).parent}: not recording")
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
        recorder.n += 1
        rec = Recording(f"r{recorder.n}", m, path, fps, limit, (w, h), who, client)
        rec.watch = bool(watch)
        try:
            threads = max(1, min(os.cpu_count() or 1, 8))
            recorder.launch(
                rec,
                scale,
                encoder_chains(
                    fmt, fps, threads, rec_q, h264_qp, limit, str(recorder.cfg.get("record_h264_encoder") or "auto")
                ),
            )
        except Exception:
            recorder.teardown(rec)
            try:
                if Path(path).exists() and Path(path).stat().st_size == 0:
                    Path(path).unlink()
            except OSError:
                pass
            raise
        recorder.active[rec.id] = rec
    threading.Thread(target=recorder.watch_recording, args=(rec,), daemon=True, name=f"record-{rec.id}").start()
    recorder.log(f"recording {rec.id} started: monitor {m.connector} {w}x{h} at {fps} fps, {rec.codec} -> {path}")
    return rec.info()


def finish(recorder: Recorder, rec: Recording, reason: str, error: str | None = None) -> None:
    """Finalize bookkeeping and report the completed recording."""
    rec.ended = time.monotonic()
    rec.reason, rec.error = reason, error
    recorder.teardown(rec)
    with recorder.lock:
        recorder.active.pop(rec.id, None)
        recorder.finished.append(rec)
        del recorder.finished[:-FINISHED_KEPT]
    info = rec.info()
    recorder.log(
        f"recording {rec.id} stopped ({reason}{': ' + error if error else ''}): {info['seconds']} s, "
        f"{info['frames']} frames, {info['bytes'] // 1000} kB"
    )
    try:
        recorder.on_finish(rec)
    except Exception as e:
        recorder.log(f"recording {rec.id}: {e!r}")
    rec.done.set()


def find(recorder: Recorder, rid: str | None = None) -> Recording:
    """Find a named or single recent recording."""
    with recorder.lock:
        if rid:
            rec = recorder.active.get(str(rid)) or next((r for r in recorder.finished if r.id == str(rid)), None)
            if rec is None:
                raise DesktopError(f"no recording {rid!r}; " + known(recorder))
            return rec
        active = [r for r in recorder.active.values() if not r.watch]
        if len(active) == 1:
            return active[0]
        if len(active) > 1:
            raise DesktopError("several recordings are running, say which `id`: " + ", ".join(r.id for r in active))
        finished = [r for r in recorder.finished if not r.watch]
        if finished:
            return finished[-1]
        raise DesktopError("no recording is running")


def known(recorder: Recorder) -> str:
    """List recording ids for an error message."""
    ids = list(recorder.active) + [r.id for r in recorder.finished[-5:]]
    return ("known: " + ", ".join(ids)) if ids else "nothing was recorded since the daemon started"


def stop(
    recorder: Recorder, rid: str | None = None, reason: str = "requested", by: object = None, *, watch: bool = False
) -> Wire:
    """Request the recording to stop and wait for completion."""
    rec = find(recorder, rid)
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


def stop_all(recorder: Recorder, reason: str) -> None:
    """Ask all recordings to stop."""
    with recorder.lock:
        recs = list(recorder.active.values())
    for rec in recs:
        rec.stop_reason = rec.stop_reason or reason
    for rec in recs:
        rec.done.wait(8)


def status(recorder: Recorder) -> Wire:
    """Report active and finished recordings."""
    with recorder.lock:
        return {
            "active": [r.info() for r in recorder.active.values()],
            "finished": [r.info() for r in recorder.finished[-10:]],
            "directory": directory(recorder),
        }
