"""Frozen configuration snapshots."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

from ..configuration import numeric

VIDEO_EXT = (".mp4", ".webm", ".mkv", ".cast")
PLAYER = "https://cdn.jsdelivr.net/npm/asciinema-player@3.8.0/dist/bundle/asciinema-player"
SILENT_AFTER = 45
STABLE_AFTER = 90
SOURCES = MappingProxyType(
    {
        "journal": ".local/state/pcctl/activity.jsonl",
        "exec": ".local/state/sandbox/exec.jsonl",
        "usage": ".local/state/sandbox/usage.jsonl",
        "limits": ".local/state/sandbox/limits.jsonl",
    }
)
SESSIONS_SRC = ".local/state/pcctl/sessions"
TASK_ID = re.compile(r"t-[0-9]{8}-[0-9]{6}-[0-9a-f]{4}")
MACHINE_ID = re.compile(
    r"t-[0-9]{8}-[0-9]{6}-[0-9a-f]{4}|s-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
)
NOT_DESKTOP = frozenset(("task", "log", "agents", "files"))
BUSY_MAX = 3 * 3600
USAGE_SILENT_AFTER = 90


@dataclass(frozen=True, slots=True)
class Config:
    """The program configuration snapshot."""

    src: str
    store: str
    listen: str
    keep: float
    headless: bool
    sessions: str
    workers_src: str
    workers_store: str
    session_quiet: int
    prices: str

    pcctl_root: str = "/opt/pcctl"
    keys_file: str | None = None
    gateway_key: str = ""

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> Config:
        """Read the program configuration from the environment."""
        env = dict(os.environ if environ is None else environ)
        src = env.get("SANDBOX_MONITOR_SOURCE") or "/sandbox-home"
        store = env.get("SANDBOX_MONITOR_STORE") or "/var/lib/sandbox-monitor"
        listen = env.get("SANDBOX_MONITOR_LISTEN", "0.0.0.0:8766")
        keep = numeric(env, "SANDBOX_MONITOR_KEEP_GB", 50.0, float) * 1e9
        headless = (env.get("SANDBOX_DESKTOP") or "1").strip().lower() in ("0", "false", "no", "off")
        sessions = env.get("SANDBOX_MONITOR_SESSIONS") or str(Path(store) / "sessions")
        workers_src = env.get("SANDBOX_MONITOR_WORKERS") or "/workers"
        workers_store = str(Path(store) / "workers")
        session_quiet = numeric(env, "SANDBOX_MONITOR_SESSION_QUIET_S", 120, int)
        prices = env.get("SANDBOX_PRICES") or "/usr/local/share/sandbox/prices.json"
        return cls(
            src=src,
            store=store,
            listen=listen,
            keep=keep,
            headless=headless,
            sessions=sessions,
            workers_src=workers_src,
            workers_store=workers_store,
            session_quiet=session_quiet,
            prices=prices,
            pcctl_root=env.get("PCCTL_ROOT") or "/opt/pcctl",
            keys_file=env.get("PCCTL_GATEWAY_KEYS"),
            gateway_key=env.get("PCCTL_GATEWAY_KEY") or "",
        )
