"""Screenshot, clipboard, window, recording and telemetry tools."""

import json
from typing import cast

from .formatting import format_history, format_recording, format_windows
from .models import Session, ToolError, Wire, rpc
from .views import after_shot, describe, get_view, image_block, shoot


def tool_screenshot(session: Session, a: Wire) -> list[Wire]:
    """Run the screenshot tool."""
    wait = None
    if a.get("wait_ms"):
        wait = {"settle_ms": int(a["wait_ms"]), "max_ms": int(a["wait_ms"]) + session.cfg["stable_max_ms"]}
    max_side = a.get("max_side")
    if a.get("region"):
        x, y, w, h = [float(v) for v in a["region"]]
        if a.get("view") == "screen":
            mon, region = a.get("monitor", 0), [x, y, w, h]
        else:
            v = get_view(session, a.get("view"))
            assert v is not None
            mon = v.monitor
            region = [v.rx + x * v.sx, v.ry + y * v.sy, w * v.sx, h * v.sy]
        shot, view = shoot(session, mon, region, max_side, wait)
        return [{"type": "text", "text": describe(shot, view)}, image_block(shot)]
    monitor = a.get("monitor")
    if isinstance(monitor, str) and monitor.lower() == "all":
        n = len(cast(list[Wire], session.daemon.call("monitors")))
        content: list[Wire] = []
        for idx in reversed(range(n)):  # monitor 0 last, so it becomes the default view
            shot, view = shoot(session, idx, None, max_side, wait)
            content[0:0] = [{"type": "text", "text": describe(shot, view)}, image_block(shot)]
        return content
    if monitor is None and a.get("view") not in (None, "", "screen"):
        previous = get_view(session, a["view"])
        assert previous is not None
        monitor = previous.monitor
    shot, view = shoot(session, monitor, None, max_side, wait)
    return [{"type": "text", "text": describe(shot, view)}, image_block(shot)]


def tool_clipboard(session: Session, a: Wire) -> list[Wire]:
    """Run the clipboard tool."""
    if a.get("action") == "set":
        if not isinstance(a.get("text"), str):
            raise ToolError("clipboard set needs text")
        r = rpc(session, "clipboard_set", text=a["text"])
        return [
            {
                "type": "text",
                "text": f"Clipboard set ({r['bytes']} bytes). It stays available while "
                f"pcctl's desktop session is open (up to {r['held_for_s']} s idle).",
            }
        ]
    got = rpc(session, "clipboard_get")
    if "text" in got:
        text = got["text"]
        if len(text) > 100_000:
            text = text[:100_000] + f"\n[... truncated, {len(got['text'])} characters in total]"
        return [{"type": "text", "text": text if text else "(clipboard holds an empty text)"}]
    if "image" in got:
        return [
            {"type": "text", "text": f"Clipboard holds an image ({got['mime']})."},
            {"type": "image", "data": got["image"], "mimeType": got["mime"]},
        ]
    return [
        {
            "type": "text",
            "text": "Clipboard is empty"
            + (f" (unsupported types: {', '.join(got.get('mimes') or [])})" if got.get("mimes") else "")
            + ".",
        }
    ]


def tool_windows(session: Session, a: Wire) -> list[Wire]:
    """Run the windows tool."""
    action = a.get("action") or "list"
    if action == "list":
        r = rpc(session, "windows", action="list")
        return [{"type": "text", "text": format_windows(r["windows"], r.get("state"))}]
    params = {k: a[k] for k in ("id", "match", "x", "y", "width", "height") if a.get(k) is not None}
    r = rpc(session, "windows", action=action, **params)
    w = r.get("window") or {}
    content: list[Wire] = [
        {
            "type": "text",
            "text": f"{'OK' if r.get('ok') else 'Not applied'}: {action} -> "
            + format_windows([w]).splitlines()[-1]
            + (f"\nNote: {r['note']}." if r.get("note") else ""),
        }
    ]
    # A window action changes the layout: show the whole monitor, not the framing of an older zoom.
    mon = w.get("monitor") if action != "close" else None
    if mon is None:
        last = get_view(session, required=False)
        mon = last.monitor if last else 0
    content += after_shot(session, a, mon, full=True)
    return content


def tool_record(session: Session, a: Wire) -> list[Wire]:
    """Run the record tool."""
    action = a.get("action")
    if action == "start":
        r = rpc(
            session,
            "record",
            action="start",
            **{k: a[k] for k in ("monitor", "seconds", "fps", "max_side", "path", "format") if a.get(k) is not None},
        )
        return [
            {
                "type": "text",
                "text": f"Recording {r['id']} started: monitor {r['monitor']} ({r['connector']}) as "
                f"{r['width']}x{r['height']} at up to {r['fps']} fps, {r.get('codec') or 'video'} -> "
                f"{r['path']}\nIt is running in the "
                f"background and stops by itself after {r['limit_s']:g} s; call record with action=stop "
                "when you are done (add frames=N to see stills of it).",
            }
        ]
    if action == "stop":
        n = max(0, min(int(a.get("frames") or 0), 12))
        r = rpc(session, "record", action="stop", id=a.get("id"), frames=n, max_side=a.get("max_side"))
        return [{"type": "text", "text": format_recording(r)}, *stills(r.get("stills"))]
    if action == "frames":
        n = max(1, min(int(a.get("frames") or 6), 12))
        r = rpc(
            session, "record", action="frames", id=a.get("id"), path=a.get("path"), frames=n, max_side=a.get("max_side")
        )
        return stills(r)
    if action in (None, "status"):
        r = rpc(session, "record", action="status")
        lines = [format_recording(x) for x in r["active"]] or ["Nothing is being recorded."]
        if r["finished"]:
            lines += ["Recent recordings:"] + ["  " + format_recording(x) for x in r["finished"][-5:]]
        return [{"type": "text", "text": "\n".join(lines) + f"\nNew recordings go to {r['directory']}."}]
    raise ToolError("action must be start, stop, status or frames")


def stills(r: Wire | None) -> list[Wire]:
    """Encode recording stills in chronological order."""
    if not r:
        return []
    content: list[Wire] = [
        {"type": "text", "text": f"{len(r['frames'])} still(s) of {r['path']} ({r['duration']:g} s), in order:"}
    ]
    for f in r["frames"]:
        content += [
            {"type": "text", "text": f"at {f['t']:g} s:"},
            {"type": "image", "data": f["data"], "mimeType": "image/jpeg"},
        ]
    return content


def tool_perf(session: Session, a: Wire) -> list[Wire]:
    """Run the perf tool."""
    detail = a.get("detail") or "now"
    if detail == "now":
        r = rpc(session, "perf", kind="snapshot", top=int(a.get("top", 5)))
        return [{"type": "text", "text": r.get("text") or json.dumps(r["snapshot"])}]
    if detail == "history":
        r = rpc(session, "perf", kind="history", seconds=int(a.get("seconds", 300)), points=30)
        return [{"type": "text", "text": format_history(r)}]
    r = rpc(session, "perf", kind="events")
    ev = r.get("events") or []
    if not ev:
        return [{"type": "text", "text": "No substantial performance changes recorded since the daemon started."}]
    import time

    return [
        {
            "type": "text",
            "text": "\n".join(f"{time.strftime('%H:%M:%S', time.localtime(e['ts']))} {e['text']}" for e in ev[-30:]),
        }
    ]
