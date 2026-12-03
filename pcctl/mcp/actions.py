"""Translate desktop actions to daemon steps."""

from .models import Session, Step, ToolError, Wire, rpc
from .views import after_shot, to_monitor


def build_step(session: Session, action: str | None, a: Wire, outer: Wire) -> Step:
    """Translate one user-level action into a daemon step. Returns (step, monitor, summary)."""
    ctx = {"view": a.get("view", outer.get("view")), "monitor": a.get("monitor", outer.get("monitor"))}
    if action in ("click", "move"):
        if a.get("x") is None or a.get("y") is None:
            raise ToolError(f"{action} needs x and y")
        mon, px, py = to_monitor(session, ctx, a["x"], a["y"])
        step: Wire = {"op": action, "monitor": mon, "x": px, "y": py}
        if action == "click":
            step.update(button=a.get("button", "left"), count=int(a.get("count", 1)), mods=a.get("modifiers"))
            what = {1: "clicked", 2: "double-clicked", 3: "triple-clicked"}.get(step["count"], "clicked")
            summary = f"{what} {step['button']} at ({a['x']:g}, {a['y']:g})"
            if a.get("modifiers"):
                summary += f" holding {a['modifiers']}"
        else:
            glide = max(0, min(int(a.get("duration_ms") or 0), 30000))
            if glide:
                step.update(smooth=True, duration_ms=glide)
            summary = f"moved pointer to ({a['x']:g}, {a['y']:g})" + (f" in {glide} ms" if glide else "")
        return step, mon, summary
    if action == "drag":
        for k in ("x", "y", "to_x", "to_y"):
            if a.get(k) is None:
                raise ToolError("drag needs x, y, to_x and to_y")
        mon, x0, y0 = to_monitor(session, ctx, a["x"], a["y"])
        unused_monitor, x1, y1 = to_monitor(session, ctx, a["to_x"], a["to_y"])
        step = {
            "op": "drag",
            "monitor": mon,
            "path": [[x0, y0], [x1, y1]],
            "button": a.get("button", "left"),
            "duration_ms": int(a.get("duration_ms", 500)),
            "mods": a.get("modifiers"),
        }
        return step, mon, f"dragged ({a['x']:g}, {a['y']:g}) -> ({a['to_x']:g}, {a['to_y']:g})"
    if action == "scroll":
        direction = a.get("direction")
        if direction not in ("up", "down", "left", "right"):
            raise ToolError("scroll needs direction: up, down, left or right")
        n = int(a.get("amount", 3))
        step = {
            "op": "scroll",
            "dx": {"left": -n, "right": n}.get(direction, 0),
            "dy": {"up": -n, "down": n}.get(direction, 0),
            "mods": a.get("modifiers"),
        }
        mon = None
        if a.get("x") is not None and a.get("y") is not None:
            mon, px, py = to_monitor(session, ctx, a["x"], a["y"])
            step.update(monitor=mon, x=px, y=py)
        return step, mon, f"scrolled {direction} {n}"
    if action == "type":
        text = a.get("text")
        if not isinstance(text, str):
            raise ToolError("type needs text")
        if a.get("enter"):
            text += "\n"
        step = {
            "op": "type",
            "text": text,
            "paste": bool(a.get("paste")),
            "paste_keys": a.get("paste_keys") or "ctrl+v",
        }
        return step, None, f"typed {len(text)} characters"
    if action == "key":
        if not a.get("keys"):
            raise ToolError("key needs keys")
        step = {"op": "key", "keys": a["keys"], "repeat": int(a.get("repeat", 1))}
        return step, None, f"pressed {a['keys']}" + (f" x{step['repeat']}" if step["repeat"] > 1 else "")
    if action == "wait":
        return {"op": "wait", "ms": int(a.get("ms", 500))}, None, f"waited {int(a.get('ms', 500))} ms"
    raise ToolError(f"unknown action {action!r}")


def run_steps(session: Session, pairs: list[Step], args: Wire) -> list[Wire]:
    """Run daemon actions and return their combined result."""
    steps = [p[0] for p in pairs]
    res = rpc(session, "actions", steps=steps)
    notes = []
    for (step, unused_monitor, summary), r in zip(pairs, res.get("results", []), strict=False):
        if step["op"] == "type" and r.get("pasted"):
            summary += f" ({r['pasted']} via clipboard paste)"
        notes.append(summary)
    mon = next((p[1] for p in reversed(pairs) if p[1] is not None), None)
    content: list[Wire] = [{"type": "text", "text": "OK: " + "; ".join(notes) + "."}]
    content += after_shot(session, args, mon, default=any(s["op"] != "wait" for s in steps))
    return content


def single(session: Session, action: str, a: Wire) -> list[Wire]:
    """Run one action."""
    return run_steps(session, [build_step(session, action, a, a)], a)


def tool_click(session: Session, a: Wire) -> list[Wire]:
    """Run the click action tool."""
    return single(session, "click", a)


def tool_move(session: Session, a: Wire) -> list[Wire]:
    """Run the move action tool."""
    return single(session, "move", a)


def tool_drag(session: Session, a: Wire) -> list[Wire]:
    """Run the drag action tool."""
    return single(session, "drag", a)


def tool_scroll(session: Session, a: Wire) -> list[Wire]:
    """Run the scroll action tool."""
    return single(session, "scroll", a)


def tool_type(session: Session, a: Wire) -> list[Wire]:
    """Run the type action tool."""
    return single(session, "type", a)


def tool_key(session: Session, a: Wire) -> list[Wire]:
    """Run the key action tool."""
    return single(session, "key", a)


def tool_actions(session: Session, a: Wire) -> list[Wire]:
    """Run the actions action tool."""
    steps = a.get("steps")
    if not isinstance(steps, list) or not steps:
        raise ToolError("steps must be a non-empty array")
    pairs = []
    for i, s in enumerate(steps):
        if not isinstance(s, dict):
            raise ToolError(f"step {i + 1} must be an object")
        try:
            pairs.append(build_step(session, s.get("action"), s, a))
        except ToolError as e:
            raise ToolError(f"step {i + 1}: {e}") from None
    return run_steps(session, pairs, a)
