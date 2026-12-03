"""Shared panel display values and time conversion."""

import math
from datetime import datetime
from types import MappingProxyType
from typing import Any

type Wire = dict[str, Any]


ROW_LIMIT = 2000
STATES = MappingProxyType(
    {
        "waiting": "ASPETTA TE",
        "working": "AL LAVORO",
        "idle": "FERMO",
        "unknown": "—",
    }
)
STATE_ORDER = MappingProxyType({state: index for index, state in enumerate(STATES)})
KINDS = MappingProxyType({"claude": "Claude", "codex": "Codex", "other": "Agente"})
CHIPS = MappingProxyType({"all": "Tutto", "desktop": "Desktop", "shell": "Comandi", "file": "File", "errors": "Errori"})


def number(value: object) -> float | None:
    """Accept a finite number, or report an absent value."""
    return value if isinstance(value, (int, float)) and math.isfinite(value) else None


def seconds_since(now: float, then: object) -> int | None:
    """Return elapsed whole seconds clamped to zero."""
    then = number(then)
    return None if then is None else max(0, int(now - then))


def elapsed(seconds: int | None) -> str:
    """Render elapsed seconds as minutes or hours."""
    if seconds is None:
        return ""
    minutes, sec = divmod(seconds, 60)
    hours, minute = divmod(minutes, 60)
    return f"{hours}:{minute:02}:{sec:02}" if hours else f"{minute}:{sec:02}"


def age(seconds: int | None) -> str:
    """Render elapsed seconds as an Italian age label."""
    if seconds is None:
        return ""
    for size, unit in ((86400, "g"), (3600, "h"), (60, "min"), (1, "s")):
        if seconds >= size or size == 1:
            return f"da {seconds // size} {unit}"
    raise AssertionError("unreachable age")


def stamp(timestamp: Any) -> datetime | None:  # noqa: ANN401 - journal timestamp boundary
    """Convert a valid timestamp to local time."""
    try:
        return datetime.fromtimestamp(timestamp)
    except (OSError, OverflowError, TypeError, ValueError):
        return None
