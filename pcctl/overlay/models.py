"""Overlay state values and immutable defaults."""

from dataclasses import dataclass
from types import MappingProxyType

COLORS = MappingProxyType({"claude": "#D97757", "codex": "#8E8E93", "other": "#4A90D9"})
KINDS = tuple(COLORS)
USE_METHODS = ("screenshot", "actions", "clipboard_get", "clipboard_set")
MIN_EXTENSION = 2
PER_MONITOR_EXTENSION = 4
LEAKY_EXTENSION = 2
REFRESH_S = 2.0
TTL_MS = 8000
MANUAL = "manual"


@dataclass
class Active:
    """One active agent or pinned band."""

    kind: str
    last: float
    until: float | None
    mons: dict[int, float] | None
