"""Render the agents command snapshot."""

import time
from typing import Any

from .. import journal

type Wire = dict[str, Any]


def span(seconds: float) -> str:
    """Format an elapsed time in the units used by the agents command."""
    seconds = max(0, int(seconds))
    if seconds < 60:
        return f"{seconds} s"
    if seconds < 3600:
        return f"{seconds // 60} min"
    return f"{seconds // 3600} h {seconds % 3600 // 60:02d} min"


def format_snapshot(snap: Wire, *, color: bool = False) -> str:
    """`pcctl agents`: a few lines per agent."""
    agents, now = snap.get("agents") or [], snap.get("now") or time.time()
    if not agents:
        return "No agent is running."

    def paint(code: str, text: str) -> str:
        return f"\033[{code}m{text}\033[0m" if color else text

    colors = journal.COLORS
    states = {
        "working": ("1;32", "working"),
        "waiting": ("1;33", "WAITING FOR YOU"),
        "idle": ("2", "idle"),
        "unknown": ("2", "no news yet"),
    }
    lines = []
    for a in agents:
        code, label = states.get(a["state"], ("2", a["state"]))
        if not a.get("alive", True):
            code, label = "2", "exited"
        since = f" for {span(now - a['state_t'])}" if a.get("state_t") and a.get("alive", True) else ""
        head = f"{paint(colors.get(a['kind'], colors['other']), a['key'].ljust(14))} {paint(code, label + since)}"
        extra = [journal.short_path(a["cwd"])] if a.get("cwd") else []
        extra += [a["model"]] if a.get("model") else []
        extra += [f"started by {a['parent']}"] if a.get("parent") else []
        extra += ["using the screen"] if a.get("desktop") else []
        lines.append(head + ("  " + " · ".join(extra) if extra else ""))
        if a["state"] == "waiting" and a.get("waiting"):
            lines.append(f"    {paint('1;33', a['waiting'])}")
        if a.get("current"):
            lines.append(f"    now   {a['current']['text']}  ({span(now - a['current']['t'])})")
        elif a.get("last"):
            mark = paint("1;31", " ✗") if a["last"].get("err") else ""
            lines.append(f"    last  {a['last']['text']}{mark}  ({span(now - a['last']['t'])} ago)")
        if a.get("prompt"):
            lines.append(f"    task  {journal.clip(' '.join(a['prompt'].split()), 110)}")
        c = a.get("counts") or {}
        done = [
            f"{c[k]} {one if c[k] == 1 else many}"
            for k, one, many in (
                ("shell", "command", "commands"),
                ("file", "file change", "file changes"),
                ("desktop", "desktop action", "desktop actions"),
                ("look", "look", "looks"),
                ("other", "other tool", "other tools"),
                ("errors", "failed", "failed"),
            )
            if c.get(k)
        ]
        if done:
            lines.append(paint("2", "    " + ", ".join(done)))
    return "\n".join(lines)
