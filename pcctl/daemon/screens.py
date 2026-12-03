"""Screenshot, recording and clipboard RPC handlers."""

from __future__ import annotations

import base64
import types
from pathlib import Path
from typing import TYPE_CHECKING

from ..desktop.models import Selector
from ..recorder import Recording
from ..recorder import frames as video_frames
from .models import UserError, Wire

if TYPE_CHECKING:
    from .state import Daemon


def rpc_screenshot(
    daemon: Daemon,
    monitor: Selector = None,
    region: list[float] | None = None,
    max_side: int | None = None,
    max_pixels: int | None = None,
    format: str = "auto",
    scale: float | None = None,
    wait: Wire | None = None,
    client: str | None = None,
    encode: str = "base64",
    path: str | None = None,
) -> Wire:
    """Return screenshot metadata and encoded image or file path."""
    shot = daemon.desktop.screenshot(monitor, region, max_side, max_pixels, format, scale, wait)
    data = shot.pop("data")
    shot["bytes"] = len(data)
    if path:
        with Path(path).open("wb") as f:
            f.write(data)
        shot["path"] = path
    elif encode == "base64":
        shot["data"] = base64.b64encode(data).decode("ascii")
    shot["monitors"] = daemon.desktop.monitors()
    st = daemon.shell.state(max_age=0.3)
    if st:
        shot["shell"] = daemon.brief_shell(st)
    return shot


def brief_shell(daemon: Daemon, st: Wire) -> Wire:
    """Return the compact pointer and focused-window description."""
    out = {"pointer": st.get("pointer"), "overview": st.get("overview"), "locked": st.get("locked")}
    fid = st.get("focused_window_id")
    if fid is not None:
        try:
            win = next((w for w in daemon.shell.windows() if w.get("id") == fid), None)
        except Exception:
            win = None
        if win:
            out["focused"] = {
                k: win.get(k) for k in ("id", "title", "wm_class", "monitor", "x", "y", "width", "height")
            }
    return out


def rpc_record(
    daemon: Daemon,
    action: str = "status",
    monitor: Selector = None,
    fps: int | None = None,
    seconds: float | None = None,
    max_side: int | None = None,
    path: str | None = None,
    id: str | None = None,
    frames: int = 0,
    client: str | None = None,
    format: str | None = None,
    *,
    watch: bool = False,
) -> Wire:
    """Start, stop, inspect or decode a recording."""
    r = daemon.recorder
    who = getattr(daemon.ctx, "agent", None)
    who = {"kind": str(who.get("kind") or "other")[:32], "key": str(who.get("key") or "")[:64]} if who else None
    if action == "start":
        info = r.start(monitor, fps, seconds, max_side, path, who=who, client=client, format=format, watch=bool(watch))
        if who and not watch:  # the band stays on for as long as the screen is being recorded
            daemon.overlay.pin(f"record:{info['id']}", who["kind"], info["limit_s"] + 10, [info["monitor"]])
        return info
    if action == "stop":
        info = r.stop(
            id,
            by=types.SimpleNamespace(
                agent=who, client=client, peer=getattr(daemon.ctx, "peer", None), req=getattr(daemon.ctx, "req", 0)
            ),
            watch=bool(watch),
        )
        if frames:
            info["stills"] = daemon.stills(info["path"], frames, max_side)
        return info
    if action == "frames":
        return daemon.stills(path or r.find(id).path, frames or 6, max_side)
    if action == "status":
        return r.status()
    raise UserError("action must be start, stop, status or frames")


def stills(daemon: Daemon, path: str | Path, count: int, max_side: int | None = None) -> Wire:
    """Encode decoded video frames for the JSON response."""
    out = video_frames(path, int(count), int(max_side) if max_side else 1024)
    for f in out["frames"]:
        f["data"] = base64.b64encode(f["data"]).decode("ascii")
    return out


def recording_finished(daemon: Daemon, rec: Recording) -> None:
    """Unpin the band and journal recording completion."""
    daemon.overlay.unpin(f"record:{rec.id}")
    info = rec.info()
    detail = {
        "action": "stop",
        **{k: info[k] for k in ("id", "monitor", "path", "seconds", "frames", "bytes")},
        "reason": rec.reason,
    }
    origin = rec.stopped_by or types.SimpleNamespace(agent=rec.who, client=rec.client, peer=None, req=0)
    daemon.record("record", detail, error=rec.error, origin=origin)


def rpc_clipboard_get(daemon: Daemon, client: str | None = None) -> Wire:
    """Return clipboard content with images encoded in base64."""
    got = daemon.desktop.clipboard_get()
    if "image" in got:
        got["image"] = base64.b64encode(got["image"]).decode("ascii")
    return got


def rpc_clipboard_set(daemon: Daemon, text: object, client: str | None = None) -> Wire:
    """Set text and report its byte count and hold interval."""
    n = daemon.desktop.clipboard_set(str(text))
    return {"bytes": n, "held_for_s": daemon.cfg["clipboard_hold_s"]}
