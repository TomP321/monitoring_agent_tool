"""Overlay state and compatibility entry points."""

import threading
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from ..shell import Shell
from . import operations
from .models import COLORS, Active


class MonitorPlace(Protocol):
    """Monitor index and compositor origin."""

    index: int
    x: int
    y: int


type Wire = dict[str, Any]


def hex_color(value: object) -> str | None:
    """Return a valid RGB color, or None."""
    value = str(value or "").strip()
    if len(value) == 7 and value[0] == "#":
        try:
            int(value[1:], 16)
            return value
        except ValueError:
            pass
    return None


@dataclass(init=False)
class Overlay:
    """State of the indicator shared by daemon requests."""

    cfg: Mapping[str, Any]
    shell: Shell
    log: Callable[[str], None]
    layout: Callable[[], Iterable[MonitorPlace]] | None
    default: Callable[[], int] | None
    enabled: bool
    hold: float
    colors: dict[str, str]
    lock: threading.Lock
    active: dict[str, Active]
    shown: str | None
    shown_areas: dict[int, str] | None
    sent_t: float
    retry_t: float
    warned: bool

    def __init__(
        self,
        cfg: Mapping[str, Any],
        shell: Shell,
        log: Callable[[str], None],
        layout: Callable[[], Iterable[MonitorPlace]] | None = None,
        default: Callable[[], int] | None = None,
    ) -> None:
        self.cfg, self.shell, self.log = cfg, shell, log
        self.layout, self.default = layout, default
        self.enabled = bool(cfg.get("overlay", True))
        self.hold = max(2.0, float(cfg.get("overlay_hold_s") or 45))
        self.colors = dict(COLORS)
        for kind, value in (cfg.get("overlay_colors") or {}).items():
            color = hex_color(value)
            if color:
                self.colors[str(kind)] = color
        self.lock = threading.Lock()
        self.active = {}
        self.shown = None
        self.shown_areas = None
        self.sent_t = 0.0
        self.retry_t = 0.0
        self.warned = False

    def note(self, method: str, agent: object, params: Wire, monitors: Iterable[int] | None = None) -> None:
        """Update activity from one daemon request."""
        operations.note(self, method, agent, params, monitors)

    def alive(self, agent: object) -> None:
        """Refresh an active agent without showing a new band."""
        operations.alive(self, agent)

    def using(self) -> set[str]:
        """Return the keys of currently active agents."""
        return operations.using(self)

    def pin(self, key: str, kind: str, seconds: float, monitors: Iterable[int] | None = None) -> None:
        """Hold the band for a recording."""
        operations.pin(self, key, kind, seconds, monitors)

    def unpin(self, key: str) -> None:
        """Release a recording band."""
        operations.unpin(self, key)

    def manual(self, kind: str | None = None, seconds: float = 5.0, monitors: Iterable[int] | None = None) -> bool:
        """Preview or hide the band."""
        return operations.manual(self, kind, seconds, monitors)

    def extension_version(self) -> int:
        """Read the current extension version."""
        return operations.extension_version(self)

    def supported(self) -> bool:
        """Check whether the extension supports the band."""
        return operations.supported(self)

    def refresh(self, *, force: bool = False) -> bool:
        """Bring the shell indicator in line with the activity."""
        return operations.refresh(self, force=force)

    def tick(self) -> bool:
        """Expire silent agents and refresh the shell indicator."""
        return operations.tick(self)

    def shutdown(self) -> None:
        """Clear all activity and hide the band."""
        operations.shutdown(self)

    def status(self) -> Wire:
        """Return the historical overlay status record."""
        return operations.status(self)
