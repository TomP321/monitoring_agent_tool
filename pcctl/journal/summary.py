"""Group operations into activity runs and render summaries."""

import time
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .common import COLORS, LIFECYCLE_OPS, Entry, category, short_path, who


@dataclass(slots=True)
class Run:
    """A contiguous run of journal activity."""

    who: str
    agent: str
    cwd: str | None
    start: float
    end: float
    ops: Counter[str] = field(default_factory=Counter)
    apps: Counter[str] = field(default_factory=Counter)
    errors: int = 0
    typed: int = 0
    total: int = 0
    prompts: int = 0
    files: Counter[str] = field(default_factory=Counter)


def run_record(run: Run) -> dict[str, Any]:
    """Expose a run in the historical summary record shape."""
    return {
        "who": run.who,
        "agent": run.agent,
        "cwd": run.cwd,
        "start": run.start,
        "end": run.end,
        "ops": run.ops,
        "apps": run.apps,
        "errors": run.errors,
        "typed": run.typed,
        "total": run.total,
        "prompts": run.prompts,
        "files": run.files,
    }


def group_runs(entries: Iterable[Entry], gap: float = 900) -> list[Run]:
    """Group entries by agent and start a new run after a gap."""
    open_runs: dict[str, Run] = {}
    done: list[Run] = []
    for e in entries:
        key = who(e)
        run = open_runs.get(key)
        if run is None or e["t"] - run.end > gap:
            if run is not None:
                done.append(run)
            run = open_runs[key] = Run(key, e.get("agent") or "manual", e.get("cwd"), e["t"], e["t"])
        run.end = max(run.end, e["t"] + (e.get("ms") or 0) / 1000)
        run.cwd = run.cwd or e.get("cwd")
        if e.get("op") in LIFECYCLE_OPS:  # not something the agent did
            run.prompts += e.get("op") == "prompt"
            continue
        run.total += 1
        run.ops[str(e.get("op"))] += 1
        if e.get("op") == "edit" and (e.get("d") or {}).get("path"):
            run.files[e["d"]["path"]] += 1
        if e.get("err"):
            run.errors += 1
        if e.get("op") == "type":
            run.typed += int((e.get("d") or {}).get("chars") or 0)
        app = (
            (e.get("focus") or {}).get("app") or (e.get("d") or {}).get("app") if e.get("op") != "screenshot" else None
        )
        if app and category(e) == "desktop":
            run.apps[app] += 1
    return sorted(done + list(open_runs.values()), key=lambda r: r.start)


def sessions(entries: Iterable[Entry], gap: float = 900) -> list[Entry]:
    """Return historical summary records ordered by start time."""
    return [run_record(run) for run in group_runs(entries, gap)]


def format_summary(entries: Iterable[Entry], *, color: bool = False, gap: float = 900) -> str:
    """Format activity runs and their aggregate counts."""
    runs = group_runs(entries, gap)
    if not runs:
        return "No operations recorded in this period."

    def paint(code: str, text: str) -> str:
        return f"\033[{code}m{text}\033[0m" if color else text

    home = str(Path.home())
    lines = []
    for r in runs:
        day = time.strftime("%Y-%m-%d", time.localtime(r.start))
        a, b = (time.strftime("%H:%M:%S", time.localtime(t)) for t in (r.start, r.end))
        span = r.end - r.start
        length = f"{span:.0f} s" if span < 120 else f"{span / 60:.0f} min"
        cwd = r.cwd or ""
        if cwd == home or cwd.startswith(home + "/"):
            cwd = "~" + cwd[len(home) :]
        lines.append(
            f"{paint('1', f'{day} {a} → {b}')} ({length})  "
            f"{paint(COLORS.get(r.agent, COLORS['other']), r.who)}" + (f"  in {cwd}" if cwd else "")
        )
        acts = sum(n for op, n in r.ops.items() if category(op) == "desktop")
        ops = ", ".join(f"{n} {op}" for op, n in r.ops.most_common())
        failed = paint("1;31", f"   {r.errors} failed") if r.errors else ""
        asked = f", {r.prompts} prompt(s)" if r.prompts else ""
        lines.append(f"  {r.total} operations ({acts} acting on the desktop){asked}: {ops}{failed}")
        if r.typed:
            lines.append(f"  typed {r.typed} characters")
        if r.files:
            names = [short_path(p, home) for p, unused_count in r.files.most_common(6)]
            more = f" and {len(r.files) - 6} more" if len(r.files) > 6 else ""
            lines.append(f"  changed {len(r.files)} file(s): " + ", ".join(names) + more)
        if r.apps:
            lines.append("  acted in: " + ", ".join(f"{app} ({n})" for app, n in r.apps.most_common(8)))
    by_agent: Counter[str] = Counter()
    for r in runs:
        by_agent[r.agent] += r.total
    lines.append("")
    lines.append(
        f"Total: {sum(by_agent.values())} operations in {len(runs)} session(s) — "
        + ", ".join(f"{k} {n}" for k, n in by_agent.most_common())
    )
    return "\n".join(lines)
