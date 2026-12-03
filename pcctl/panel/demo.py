"""Demonstration panel samples."""

import threading
import time
from datetime import datetime, timedelta
from itertools import cycle

from .activity import activity_row
from .common import Wire
from .workers import DaemonEmit, JournalEmit


def demo_worker(stop: threading.Event, emit_daemon: DaemonEmit, emit_journal: JournalEmit) -> None:
    """Emit the fixed demonstration activity and hardware sample."""
    now = time.time()
    root = "~/progetti/atlante"
    agents: list[Wire] = [
        {
            "key": "claude:16511",
            "kind": "claude",
            "pid": 16511,
            "state": "working",
            "state_t": now - 180,
            "seen": now,
            "cwd": root,
            "model": "Claude Sonnet",
            "desktop": True,
            "current": {"text": "$ npm test -- --watch", "t": now - 42},
            "prompt": "Correggi i test che falliscono dopo la migrazione del catalogo.",
            "counts": {"shell": 12, "file": 4, "desktop": 30, "errors": 1},
        },
        {
            "key": "codex:10746",
            "kind": "codex",
            "pid": 10746,
            "state": "waiting",
            "state_t": now - 70,
            "seen": now - 70,
            "cwd": root,
            "model": "gpt-6.2-sol",
            "parent": "claude:16511",
            "waiting": "Serve il tuo permesso per accedere alla cartella dei risultati.",
            "prompt": "Controlla il report di integrazione per il nuovo catalogo.",
            "last": {"text": "$ python -m unittest", "err": True},
            "counts": {"shell": 4, "errors": 1},
        },
    ]
    snapshot = {
        "cpu": {"pct": 26, "temp_c": 53},
        "mem": {"used_mb": 4710, "total_mb": 30972},
        "gpus": [{"index": 0, "util_pct": 92, "temp_c": 74, "vram_used_mb": 2560, "vram_total_mb": 12282}],
    }
    samples: list[tuple[int, str, Wire, Wire]] = [
        (0, "prompt", {"text": agents[0]["prompt"]}, {}),
        (
            1,
            "shell",
            {"cmd": "python -m unittest\npython -m pytest tests/integration -q", "exit": 1},
            {"ms": 1850, "err": "exit 1 · test_catalog_import fallito"},
        ),
        (0, "edit", {"path": root + "/src/catalog.js", "add": 12, "del": 3}, {"ms": 21}),
        (0, "click", {"x": 150, "y": 320}, {"focus": {"app": "Firefox", "title": "Catalogo di prova"}}),
        (1, "read", {"path": root + "/README.md"}, {}),
        (2, "edit", {"path": "~/progetti/strumenti/README.md", "add": 3}, {}),
        (0, "shell", {"cmd": "npm test -- --watch"}, {"ms": 4200}),
        (1, "waiting", {"message": agents[1]["waiting"]}, {}),
        (0, "screenshot", {"size": [1430, 804]}, {"focus": {"app": "Firefox", "title": "Catalogo di prova"}}),
    ]

    def entry(sample: tuple[int, str, Wire, Wire], stamp: float) -> Wire:
        index, op, details, extra = sample
        agent = agents[index]
        return {
            "t": stamp,
            "agent": agent["kind"],
            "key": agent["key"],
            "cwd": agent["cwd"],
            "op": op,
            "d": details,
            **extra,
        }

    date = datetime.fromtimestamp(now).date() - timedelta(days=1)
    yesterday = datetime.combine(date, datetime.min.time()).timestamp()
    history = [entry(sample, yesterday + 50000 + i * 9) for i, sample in enumerate(samples)]
    count = 72
    stream = cycle(samples)
    history += [entry(next(stream), now - (count - i) * 120) for i in range(count)]
    day = datetime.fromtimestamp(now).date()
    count = sum(datetime.fromtimestamp(e["t"]).date() == day for e in history)
    emit_journal([activity_row(e) for e in history], count)
    while not stop.is_set():
        emit_daemon(agents, time.time(), snapshot, "modalità dimostrativa")
        if stop.wait(2):
            break
        stamp = time.time()
        new_day = datetime.fromtimestamp(stamp).date()
        count = count + 1 if new_day == day else 1
        day = new_day
        emit_journal([activity_row(entry(next(stream), stamp))], count)
