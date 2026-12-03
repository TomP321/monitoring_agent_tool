"""Journal request context and agent-state updates."""

from __future__ import annotations

import time
import traceback
from pathlib import Path
from typing import TYPE_CHECKING, cast

from .. import agent as agent_mod
from .. import journal
from .models import RequestContext, Wire, log

if TYPE_CHECKING:
    from .state import Daemon


def record(
    daemon: Daemon,
    op: object,
    detail: Wire | None = None,
    t0: float | None = None,
    focus: Wire | None = None,
    error: object = None,
    origin: object = None,
) -> None:
    """Write one operation using its request context."""
    try:
        ctx = cast(RequestContext, origin if origin is not None else daemon.ctx)
        elapsed = time.monotonic() - t0 if t0 is not None else 0.0
        started = time.time() - elapsed
        e: Wire = {"t": round(started, 3), "time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(started))}
        who, peer = getattr(ctx, "agent", None), getattr(ctx, "peer", None)
        if who is None and peer:  # a client that did not say: look at its process tree ourselves
            who = agent_mod.detect_pid(peer)
        if who:
            kind, key = str(who.get("kind") or "other")[:32], str(who.get("key") or "")[:64]
            e["agent"] = kind
            if key:
                e["key"] = key
                cwd = daemon.cwd_for(key)
                if cwd:
                    e["cwd"] = cwd
        if getattr(ctx, "client", None):
            e["client"] = str(ctx.client)[:120]
        if peer:
            e["pid"] = peer
        e["req"] = getattr(ctx, "req", 0)
        e["op"] = str(op)
        if detail:
            e["d"] = detail
        if t0 is not None:
            e["ms"] = round(elapsed * 1000)
        if focus:
            e["focus"] = focus
        if error is not None:
            e["err"] = str(error)[:500]
            ctx.failed = True
        daemon.write_entry(e)
    except Exception:
        log(traceback.format_exc())


def write_entry(daemon: Daemon, entry: Wire) -> None:
    """Append the journal entry and update the tracker."""
    daemon.journal.write(entry)
    try:
        daemon.tracker.apply(entry)
    except Exception:
        log(traceback.format_exc())


def cwd_for(daemon: Daemon, key: str) -> str | None:
    """Cache the working directory of the identified agent process."""
    if key not in daemon.agent_cwd:
        if len(daemon.agent_cwd) > 200:
            daemon.agent_cwd.clear()
        try:
            daemon.agent_cwd[key] = str(Path(f"/proc/{int(key.rsplit(':', 1)[1])}/cwd").readlink())
        except (OSError, ValueError, IndexError):
            daemon.agent_cwd[key] = None
    return daemon.agent_cwd[key]


def focus(daemon: Daemon) -> Wire | None:
    """Return the focused window description, if known."""
    try:
        st = daemon.shell.state()
        fid = st.get("focused_window_id") if st else None
        if fid is None:
            return None
        return journal.window_brief(next((w for w in daemon.shell.windows() if w.get("id") == fid), None))
    except Exception:
        return None
