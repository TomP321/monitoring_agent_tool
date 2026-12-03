"""Time parsing and journal filters."""

import re
import time
from collections.abc import Callable, Iterable
from types import MappingProxyType

from .common import LIFECYCLE_OPS, OBSERVE_OPS, Entry, category, who
from .rendering import format_entry

SPAN = re.compile(r"(\d+(?:\.\d+)?)\s*(s|sec|m|min|h|d|w)")
UNITS = MappingProxyType({"s": 1, "sec": 1, "m": 60, "min": 60, "h": 3600, "d": 86400, "w": 604800})


def parse_when(text: str, now: float | None = None) -> float:
    """Parse a relative or local calendar time to epoch seconds."""
    now = time.time() if now is None else now
    s = str(text).strip().lower()
    m = SPAN.fullmatch(s)
    if m:
        return now - float(m.group(1)) * UNITS[m.group(2)]
    midnight = time.mktime((*time.localtime(now)[:3], 0, 0, 0, 0, 0, -1))
    if s == "today":
        return midnight
    if s == "yesterday":
        return time.mktime((*time.localtime(midnight - 43200)[:3], 0, 0, 0, 0, 0, -1))
    for fmt in ("%H:%M", "%H:%M:%S"):
        try:
            t = time.strptime(s, fmt)
        except ValueError:
            continue
        return time.mktime((*time.localtime(now)[:3], t.tm_hour, t.tm_min, t.tm_sec, 0, 0, -1))
    for fmt in ("%Y-%m-%d", "%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dt%H:%M", "%Y-%m-%dt%H:%M:%S"):
        try:
            t = time.strptime(s, fmt)
        except ValueError:
            continue
        return time.mktime((*t[:6], 0, 0, -1))
    raise ValueError(
        f"cannot read {text!r} as a time: use 30m, 2h, 3d, today, yesterday, 16:30, 2026-11-28 or '2026-11-28 16:30'"
    )


def make_filter(
    agent: str | None = None,
    ops: str | Iterable[str] | None = None,
    *,
    acts: bool = False,
    errors: bool = False,
    grep: str | None = None,
    since: float | None = None,
    until: float | None = None,
    kinds: str | Iterable[str] | None = None,
) -> Callable[[Entry], bool]:
    """Build the journal predicate from the requested filters."""
    agent = agent.lower() if agent else None
    kinds = {k.strip().lower() for k in kinds.split(",") if k.strip()} if isinstance(kinds, str) else set(kinds or ())
    ops = {o.strip().lower() for o in ops.split(",") if o.strip()} if isinstance(ops, str) else set(ops or ())
    grep = grep.lower() if grep else None

    def keep(e: Entry) -> bool:
        if since is not None and e["t"] < since:
            return False
        if until is not None and e["t"] > until:
            return False
        if agent and agent not in (str(e.get("agent") or "manual").lower(), who(e).lower()):
            return False
        if ops and str(e.get("op")).lower() not in ops:
            return False
        if acts and (e.get("op") in OBSERVE_OPS or e.get("op") in LIFECYCLE_OPS):
            return False
        if kinds and category(e) not in kinds:
            return False
        if errors and not e.get("err"):
            return False
        return not (grep and grep not in format_entry(e, date=True).lower())

    return keep
