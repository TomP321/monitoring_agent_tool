"""Panel worker threads without GTK dependencies."""

import threading
import time
from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import cast

from .. import journal, videos
from ..client import Client, DaemonError, DaemonUnavailable
from ..configuration import Configuration
from .activity import Activity, activity_row
from .common import Wire, number, stamp

type JournalEmit = Callable[[list[Activity], int | None], None]
type DaemonEmit = Callable[[list[Wire], float | None, Wire, str], None]
type VideoEmit = Callable[[list[Wire], str], None]


def without_overlap[T](history: list[T], incoming: list[T]) -> list[T]:
    """Drop the incoming prefix already collected from the journal."""
    # The tail is opened before loading history. Drop the prefix already included by collect().
    if history:
        for i in range(len(incoming) - 1, -1, -1):
            if incoming[i] == history[-1]:
                size = min(i + 1, len(history))
                if incoming[i + 1 - size : i + 1] == history[-size:]:
                    return incoming[i + 1 :]
    return incoming


def load_journal(tail: journal.Tailer, today: date) -> tuple[list[Wire], int]:
    """Read recent history without double-counting the active tail."""
    midnight = datetime.combine(today, datetime.min.time()).timestamp()
    tomorrow = datetime.combine(today + timedelta(days=1), datetime.min.time()).timestamp()

    def is_today(entry: Wire) -> bool:
        return bool(midnight <= entry["t"] < tomorrow)

    today_entries = journal.collect(keep=is_today, since=midnight)
    history = journal.collect(limit=400)
    batch = tail.poll()
    new_today = without_overlap(today_entries, list(filter(is_today, batch)))
    return history + without_overlap(history, batch), len(today_entries) + len(new_today)


def journal_worker(stop: threading.Event, emit: JournalEmit) -> None:
    """Tail journal activity and emit counts until stopped."""
    tail = None
    day, count = None, 0
    try:
        while not stop.is_set():
            try:
                today = datetime.now().date()
                if tail is None:
                    tail = journal.Tailer()
                    incoming, count = load_journal(tail, today)
                else:
                    incoming = tail.poll()
                    if day != today:
                        count = 0
                    for entry in incoming:
                        timestamp = stamp(entry.get("t"))
                        count += timestamp is not None and timestamp.date() == today
                day = today
                emit([activity_row(entry) for entry in incoming], count)
            except OSError:
                if day is None and tail is not None:
                    tail.close()
                    tail = None
                emit([], None)
            stop.wait(0.4)
    finally:
        if tail is not None:
            tail.close()


def daemon_worker(stop: threading.Event, emit: DaemonEmit) -> None:
    """Poll the daemon, retaining one client through transient failures."""
    client = Client("panel", autostart=True, timeout=3.0)
    snapshot: Wire = {}
    turn = 0
    try:
        while not stop.is_set():
            start = time.monotonic()
            agents: list[Wire] = []
            now: float | None = None
            status = "demone connesso"
            try:
                try:
                    reply = cast(Wire, client.call("agents") or {})
                    agents = reply.get("agents") or []
                    now = number(reply.get("now"))
                except DaemonError as error:
                    status = (
                        "dati degli agenti non disponibili"
                        if "unknown method" in str(error).casefold()
                        else "errore nel caricamento degli agenti"
                    )
                try:
                    if turn % 2 == 0:  # the sampler itself measures every two seconds
                        snapshot = (
                            cast(Wire, client.call("perf", kind="snapshot", text=False) or {}).get("snapshot") or {}
                        )
                except DaemonError:
                    snapshot = {}
                    status += " · dati hardware non disponibili"
            except DaemonUnavailable:
                snapshot = {}
                status = "demone non raggiungibile"
            turn += 1
            emit(agents, now, snapshot, status)
            stop.wait(max(0, 1 - (time.monotonic() - start)))
    finally:
        client.close()


def videos_worker(stop: threading.Event, emit: VideoEmit, wake: threading.Event, cfg: Configuration) -> None:
    """Poll the recording inventory and its journal metadata."""
    client = Client("panel-videos", autostart=False, timeout=3.0)
    known, tail = None, None
    try:
        while not stop.is_set():
            try:
                if known is None:
                    tail = journal.Tailer()
                    known = videos.notes(journal.collect(keep=videos.is_record))
                else:
                    videos.notes(cast(journal.Tailer, tail).poll(), known)
                directory, active = videos.default_directory(cfg), []
                try:
                    status = cast(Wire, client.call("record", action="status") or {})
                    directory = status.get("directory") or directory
                    active = [r.get("path") for r in status.get("active") or []]
                except (DaemonError, DaemonUnavailable):
                    pass
                emit(videos.library(directory, known, active), directory)
            except OSError:
                emit([], "")
            wake.wait(3)
            wake.clear()
    finally:
        client.close()
        if tail is not None:
            tail.close()
