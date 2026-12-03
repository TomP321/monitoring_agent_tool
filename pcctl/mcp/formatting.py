"""Render MCP result text."""

from .models import Wire


def format_recording(r: Wire) -> str:
    """Format the status of a recording."""
    if r.get("active"):
        return (
            f"Recording {r['id']} is running: monitor {r['monitor']}, {r['seconds']:g} s so far of at most "
            f"{r['limit_s']:g} s, {r['frames']} frames, {r['bytes'] / 1e6:.1f} MB -> {r['path']}"
        )
    why = r.get("reason") or "stopped"
    text = (
        f"Recording {r['id']} {'had already ended' if r.get('already_stopped') else 'ended'} ({why}): "
        f"{r['seconds']:g} s of monitor {r['monitor']}, {r['width']}x{r['height']}, {r['frames']} frames, "
        f"{r['bytes'] / 1e6:.1f} MB -> {r['path']}"
    )
    return text + (f"\nError: {r['error']}" if r.get("error") else "")


def format_windows(wins: list[Wire], state: Wire | None = None) -> str:
    """Format the window table and optional shell state."""
    if not wins:
        return "No windows are open."
    lines = ["id | title | app | monitor | workspace | x,y WxH | state"]
    for w in wins:
        flags = [f for f in ("focused", "minimized", "maximized", "fullscreen", "above") if w.get(f)]
        title = str(w.get("title") or "")
        if len(title) > 70:
            title = title[:67] + "..."
        lines.append(
            f"{w.get('id')} | {title} | {w.get('wm_class') or w.get('app_id') or '?'} | "
            f"{w.get('monitor')} | {'all' if w.get('workspace') == -1 else w.get('workspace')} | "
            f"{w.get('x')},{w.get('y')} {w.get('width')}x{w.get('height')} | "
            f"{' '.join(flags) or '-'}"
        )
    if state:
        ws = state.get("workspace") or {}
        lay = state.get("layout") or {}
        lines.append(
            f"(top of stack first; workspace {ws.get('index')} of {ws.get('count')}; keyboard layout "
            f"{lay.get('id') or lay.get('short_name')}; pointer at desktop {state.get('pointer')})"
        )
    return "\n".join(lines)


def format_history(h: Wire) -> str:
    """Format telemetry history and aggregate statistics."""
    ts = h.get("ts") or []
    if not ts:
        return "No history yet."
    out = [f"{len(ts)} points, one every {h.get('interval_s', '?')} s (oldest first):"]
    for key, label in (
        ("cpu_pct", "CPU %"),
        ("mem_used_mb", "RAM used MB"),
        ("gpu_util_pct", "GPU %"),
        ("vram_used_mb", "VRAM used MB"),
        ("cpu_temp_c", "CPU °C"),
        ("gpu_temp_c", "GPU °C"),
    ):
        vals = [v for v in (h.get(key) or []) if v is not None]
        if not vals:
            continue
        series = " ".join("-" if v is None else f"{v:.0f}" for v in h[key])
        out.append(f"{label}: min {min(vals):.0f} avg {sum(vals) / len(vals):.0f} max {max(vals):.0f} | {series}")
    return "\n".join(out)
