"""Input action request dispatch and journaling."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from .. import journal
from ..desktop import DesktopError
from ..desktop.models import Selector
from ..keys import KeyError_
from .models import UserError, Wire

if TYPE_CHECKING:
    from .state import Daemon


def rpc_actions(daemon: Daemon, steps: list[Wire], client: str | None = None) -> Wire:
    """Execute input steps in order and journal each result."""
    if not isinstance(steps, list) or not steps:
        raise UserError("steps must be a non-empty list")
    d = daemon.desktop
    results = []
    last_monitor: Selector = None
    for i, step in enumerate(steps):
        op = step.get("op")
        info: Wire = {}
        focus = daemon.focus() if op in journal.KEYBOARD_OPS else None
        t0 = time.monotonic()
        try:
            res: Wire = {"op": op}
            if op == "move":
                mon, x, y = daemon.where(step)
                info.update(monitor=d.monitor(mon).index, x=round(x), y=round(y))
                glide = (
                    max(0, min(int(step.get("duration_ms") or 0), 30000))
                    if step.get("smooth")
                    else daemon.default_glide()
                )
                if glide:
                    info["glide_ms"] = glide
                d.move(mon, x, y, smooth=bool(glide), duration_ms=glide, start=daemon.pointer_now() if glide else None)
                last_monitor = mon
            elif op == "click":
                mon, x, y = daemon.where(step)
                info.update(
                    monitor=d.monitor(mon).index,
                    x=round(x),
                    y=round(y),
                    button=step.get("button", "left"),
                    count=step.get("count", 1),
                )
                if step.get("mods"):
                    info["mods"] = step["mods"]
                glide = daemon.default_glide()
                if glide:  # travel there first, so that a recording shows where it went
                    info["glide_ms"] = glide
                    d.move(mon, x, y, smooth=True, duration_ms=glide, start=daemon.pointer_now())
                d.click(
                    mon,
                    x,
                    y,
                    step.get("button", "left"),
                    step.get("count", 1),
                    step.get("mods"),
                    step.get("hold_ms", 40),
                )
                last_monitor = mon
            elif op == "drag":
                pts = step.get("path") or []
                path: list[tuple[float, float]] = []
                mon = step.get("monitor")
                for p in pts:
                    if step.get("global"):
                        m, px, py = d.monitor_at(float(p[0]), float(p[1]))
                        mon = m.index
                        path.append((px, py))
                    else:
                        path.append((float(p[0]), float(p[1])))
                info.update(monitor=d.monitor(mon).index, button=step.get("button", "left"))
                if path:
                    info.update({"from": [round(v) for v in path[0]], "to": [round(v) for v in path[-1]]})
                if step.get("mods"):
                    info["mods"] = step["mods"]
                d.drag(mon, path, step.get("button", "left"), step.get("duration_ms", 500), step.get("mods"))
                last_monitor = mon
            elif op == "scroll":
                scroll_mon: Selector = None
                scroll_x: float | None = None
                scroll_y: float | None = None
                info.update(dx=step.get("dx", 0), dy=step.get("dy", 0))
                if step.get("mods"):
                    info["mods"] = step["mods"]
                if step.get("x") is not None and step.get("y") is not None:
                    scroll_mon, scroll_x, scroll_y = daemon.where(step)
                    info.update(monitor=d.monitor(scroll_mon).index, x=round(scroll_x), y=round(scroll_y))
                    last_monitor = scroll_mon
                d.scroll(scroll_mon, scroll_x, scroll_y, step.get("dx", 0), step.get("dy", 0), step.get("mods"))
            elif op == "key":
                info.update(keys=step.get("keys") or step.get("key") or "", repeat=step.get("repeat", 1))
                d.key(step.get("keys") or step.get("key") or "", step.get("repeat", 1), step.get("hold_ms", 0))
            elif op == "type":
                text = step.get("text") or ""
                info["chars"] = len(text)
                if daemon.journal.text:
                    info["text"] = journal.clip(text)
                res.update(
                    d.type_text(text, step.get("delay_ms"), bool(step.get("paste")), step.get("paste_keys") or "ctrl+v")
                )
                if res.get("pasted"):
                    info["pasted"] = res["pasted"]
            elif op == "wait":
                time.sleep(min(float(step.get("ms", 0)), 60_000) / 1000)
            elif op in ("keydown", "keyup"):
                info["key"] = step.get("key") or ""
                d.key_state(step.get("key") or "", op == "keydown")
            elif op in ("mousedown", "mouseup"):
                info["button"] = step.get("button", "left")
                d.button(step.get("button", "left"), op == "mousedown")
            elif op == "release_all":
                d.release_all()
            else:
                raise UserError(f"unknown op {op!r}")
            results.append(res)
            if op != "wait":
                daemon.record(op, info, t0, focus or (daemon.focus() if op in journal.POINTER_OPS else None))
        except Exception as e:
            daemon.record(op, info, t0, focus, error=e)
            d.release_all()
            if isinstance(e, (UserError, DesktopError, KeyError_, ValueError)):
                raise UserError(
                    f"step {i + 1} ({op}): {e}" + (f" — {i} earlier step(s) were executed" if i else "")
                ) from e
            raise
    return {"done": len(results), "results": results, "monitor": last_monitor}
