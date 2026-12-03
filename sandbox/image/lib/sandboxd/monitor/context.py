"""Live process state."""

import json
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from ..common import Document
from ..pcctl_api import GatewayAPI, JournalAPI, gateway, journal
from .configuration import Config


@dataclass(init=False)
class Monitor:
    """Live monitor state."""

    config: Config
    gateway: GatewayAPI
    journal: JournalAPI
    state_lock: threading.Lock
    status: Document

    def __init__(self, config: Config) -> None:
        self.config = config
        self.gateway = gateway(config.pcctl_root)
        self.journal = journal(config.pcctl_root)
        self.state_lock = threading.Lock()
        self.status: Document = {
            "started": time.time(),
            "sources": {},
            "videos": 0,
            "recording": (
                {
                    "alive": None,
                    "last_frame": None,
                    "headless": True,
                    "note": "no desktop: no screen to record; tasks are recorded as terminal sessions",
                }
                if config.headless
                else {"alive": None, "last_frame": None}
            ),
        }


def event(state: Monitor, kind: str, **detail: object) -> None:
    """Append and print a monitor event."""
    e = {"t": round(time.time(), 3), "time": time.strftime("%Y-%m-%d %H:%M:%S"), "event": kind, **detail}
    with (Path(state.config.store) / "events.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(e, ensure_ascii=False) + "\n")
    say(f"EVENT {kind} {json.dumps(detail, ensure_ascii=False)}")


def say(msg: str) -> None:
    """Write a service log message."""
    print(f"{time.strftime('%H:%M:%S')} {msg}", flush=True)
