"""The subscription limits of the agents (Claude's 5-hour and weekly windows), written down whenever Claude
Code reports them, to ~/.local/state/sandbox/limits.jsonl; the monitor copies the file and puts the figures
first in its usage reports (/monitor/usage, /monitor/limits, log/usage.txt of each session).

    sandbox-limits statusline     Claude Code's status line command: reads the session state on stdin, records
                                  rate_limits, prints one line (model · 5h · week)
    sandbox-limits record JSON    record one observation given as JSON (used by the `task` runner)
"""

from __future__ import annotations

import contextlib
import json
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from .common import Document, iso_timestamp


@dataclass(frozen=True, slots=True)
class Config:
    out: Path

    @classmethod
    def from_env(cls) -> Config:
        out = Path("~").expanduser() / ".local/state/sandbox/limits.jsonl"
        return cls(out=out)


WINDOWS = {"five_hour": 300, "seven_day": 10080}


def pct(v: object) -> float | None:
    """A used share as a percentage: Claude reports 0.27 in some places and 27 in others."""
    try:
        number = float(cast(str | float, v))
    except (TypeError, ValueError):
        return None
    return round(number * 100 if number <= 1.0 else number, 1)


def normalize(src: object) -> Document:
    """{"five_hour": {...}, "seven_day": {...}} from what Claude Code gives (status line rate_limits or the
    unifiedWindows of a rate_limit_event)."""
    out = {}
    for name in WINDOWS:
        w = src.get(name) if isinstance(src, dict) else None
        if not isinstance(w, dict):
            continue
        used = next((pct(w[k]) for k in ("used_percentage", "used_percent", "utilization", "used") if k in w), None)
        resets = next((w[k] for k in ("resets_at", "resetsAt", "reset_at") if k in w), None)
        if isinstance(resets, str):
            try:
                resets = iso_timestamp(resets)
            except ValueError:
                resets = None
        if used is not None:
            out[name] = {"used_pct": used, "resets_at": resets, "window_min": WINDOWS[name]}
    return out


def record(config: Config, agent: str, windows: Document, source: str) -> None:
    if not windows:
        return
    (config.out.parent).mkdir(exist_ok=True, parents=True)
    with config.out.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"t": round(time.time(), 3), "agent": agent, "source": source, **windows}) + "\n")


def statusline(config: Config) -> None:
    try:
        doc = json.load(sys.stdin)
    except ValueError:
        doc = {}
    windows = normalize(doc.get("rate_limits") or {})
    with contextlib.suppress(OSError):
        record(config, "claude", windows, "statusline")
    model = (doc.get("model") or {}).get("display_name") or ""
    parts = [model] if model else []
    for name, label in (("five_hour", "5h"), ("seven_day", "week")):
        if name in windows:
            parts.append(f"{label} {windows[name]['used_pct']:.0f}%")
    print(" · ".join(parts) or "sandbox")


def main(argv: list[str] | None = None) -> int:
    config = Config.from_env()
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["statusline"]:
        statusline(config)
        return 0
    if argv[:1] == ["record"] and len(argv) >= 2:
        record(config, argv[2] if len(argv) > 2 else "claude", normalize(json.loads(argv[1])), "task")
        return 0
    print(__doc__)
    return 2
