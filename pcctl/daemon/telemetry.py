"""Performance requests and per-client note throttling."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from .models import UserError, Wire

if TYPE_CHECKING:
    from ..perf import PerfSampler
    from .state import Daemon


def need_perf(daemon: Daemon) -> PerfSampler:
    """Return the sampler or report why it is unavailable."""
    if daemon.perf is None:
        raise UserError(
            "performance sampler is not available"
            + (f" ({daemon.perf_import_error})" if daemon.perf_import_error else "")
        )
    return daemon.perf


def rpc_perf(
    daemon: Daemon,
    kind: str = "snapshot",
    client: str | None = None,
    top: int = 5,
    seconds: int = 300,
    points: int = 60,
    since_id: int = 0,
    *,
    peek: bool = False,
    force: bool = False,
    text: bool = True,
) -> Wire:
    """Dispatch snapshot, history, event and change requests."""
    p = daemon.need_perf()
    from ..perf import format_snapshot

    if kind == "snapshot":
        snap = p.snapshot(top=int(top))
        return {"snapshot": snap, "text": format_snapshot(snap, top=min(int(top), 5)) if text else None}
    if kind == "history":
        return p.history(seconds=int(seconds), points=int(points))
    if kind == "events":
        return {"events": p.events(since_id=int(since_id))}
    if kind == "changes":
        return daemon.perf_changes(client or "anon", peek=peek, force=force)
    raise UserError("kind must be snapshot, history, events or changes")


def perf_changes(daemon: Daemon, client: str, *, peek: bool = False, force: bool = False) -> Wire:
    """Return a rate-limited client performance note."""
    p = daemon.perf
    if p is None:
        return {}
    from ..perf import format_changes, format_snapshot

    now = time.monotonic()
    last = daemon.perf_alert_t.get(client, 0)
    if not force and now - last < float(daemon.cfg["perf_alert_min_interval_s"]):
        return {}
    ch = p.changes(client, peek=peek, force=force)
    if not ch:
        return {}
    if not peek:
        if len(daemon.perf_alert_t) > 500:
            daemon.perf_alert_t.clear()
        daemon.perf_alert_t[client] = now
    if force and not ch.get("items"):
        return {"text": format_snapshot(ch["snapshot"]), "changes": ch}
    return {"text": format_changes(ch), "changes": ch}
