"""Agent state transitions and snapshot construction."""

import contextlib
import time
from collections.abc import Iterable, Mapping
from dataclasses import asdict
from typing import Any

from .. import activity, journal
from .. import agent as agent_mod
from .models import (
    COUNTED,
    IDLE_NOTIFICATIONS,
    STALE_CALL_S,
    AgentState,
    CompletedCall,
    RunningCall,
    State,
    TrackerContext,
    Wire,
    pid_from_key,
)


def set_state(agent: AgentState, state: State, t: float) -> None:
    """Update the turn state and clear a previous wait when appropriate."""
    if agent.state != state:
        agent.state, agent.state_t = state, t
    if state != State.WAITING:
        agent.waiting = None


def get_agent(tracker: TrackerContext, key: str, kind: str, t: float) -> AgentState:
    """Find or create an agent by its reported identity."""
    a = tracker.agents.get(key)
    if a is None:
        if len(tracker.agents) > 300:  # runaway protection: forget the oldest that are gone
            for k in [k for k, v in tracker.agents.items() if not v.alive][:100]:
                del tracker.agents[k]
        a = tracker.agents[key] = AgentState(key, kind if kind in agent_mod.KINDS else "other", pid_from_key(key), t, t)
    return a


def apply(tracker: TrackerContext, e: Wire) -> None:
    """Take note of one journal entry. Entries without an agent (manual commands) are not tracked."""
    key, kind = e.get("key"), e.get("agent")
    if not key or not kind or not isinstance(e.get("t"), (int, float)):
        return
    op = e.get("op")
    detail = e.get("d")
    d: Wire = detail if isinstance(detail, dict) else {}
    t = e["t"]
    end = t + (e.get("ms") or 0) / 1000
    with tracker.lock:
        a = get_agent(tracker, str(key), str(kind), t)
        a.seen = max(a.seen or 0, end)
        a.first = min(a.first, t)
        if a.ended is not None and op != "session_end":  # it spoke again: it is not gone
            a.ended, a.alive = None, True
        a.cwd = e.get("cwd") or a.cwd
        a.session = e.get("session") or a.session
        a.model = e.get("model") or a.model
        if op == "prompt":
            # A prompt may arrive in the middle of a turn: the calls in progress go on.
            auto = d.get("auto") or activity.AUTOMATIC.match(str(d.get("text") or ""))
            if not auto or a.turn_t is None:  # a task result is not what the user asked
                a.prompt, a.turn_t = d.get("text") or None, t
            set_state(a, State.WORKING, t)
        elif op == "turn_end":
            a.running.clear()
            set_state(a, State.IDLE, end)
        elif op == "session_start":
            a.model = d.get("model") or a.model
            if a.state == "unknown":
                set_state(a, State.IDLE, t)
        elif op == "session_end":
            a.running.clear()
            a.ended, a.alive = end, False
            set_state(a, State.IDLE, end)
        elif op == "waiting":
            if d.get("type") in IDLE_NOTIFICATIONS:
                if a.state != "working" or not a.running:
                    set_state(a, State.IDLE, t)
            else:
                set_state(a, State.WAITING, t)
                a.waiting = d.get("message") or "needs your attention"
        else:
            cat = journal.category(e)
            a.counts[cat if cat in COUNTED else "other"] += 1
            if e.get("err"):
                a.counts["errors"] += 1
            a.last = CompletedCall(op, journal.describe(e), end, bool(e.get("err")))
            set_state(a, State.WORKING, t)  # it is doing things: a turn is in progress


def about(tracker: TrackerContext, who: Wire | None, model: str | None = None, session: str | None = None) -> None:
    """What a hook says about its agent besides the event itself."""
    if isinstance(who, dict) and who.get("key") in tracker.agents and (model or session):
        with tracker.lock:
            a = tracker.agents[who["key"]]
            a.model, a.session = model or a.model, session or a.session


def begin(
    tracker: TrackerContext,
    who: Wire | None,
    op: str,
    text: str,
    session: str | None = None,
    cwd: str | None = None,
    call: object = None,
    t: float | None = None,
) -> None:
    """Record the start of a tool call."""
    if not isinstance(who, dict) or not who.get("key"):
        return
    t = tracker.clock() if t is None else t
    with tracker.lock:
        a = get_agent(tracker, str(who["key"]), str(who.get("kind") or "other"), t)
        a.seen = t
        a.cwd, a.session = cwd or a.cwd, session or a.session
        for old in [k for k, c in a.running.items() if t - c.t > STALE_CALL_S]:
            del a.running[old]  # its end was never reported (the agent was interrupted)
        if len(a.running) >= 50:
            a.running.clear()
        a.running[str(call or f"call-{t}")] = RunningCall(op, text, t)
        set_state(a, State.WORKING, t)


def finish(tracker: TrackerContext, who: Wire | None, call: object = None, t: float | None = None) -> None:
    """A tool call ended (its journal entry, if any, comes right after). Without an id: all of them."""
    if isinstance(who, dict) and who.get("key") in tracker.agents:
        with tracker.lock:
            a = tracker.agents[who["key"]]
            if call is None or str(call) not in a.running:
                if call is None or len(a.running) == 1:
                    a.running.clear()
            else:
                del a.running[str(call)]
            a.seen = tracker.clock() if t is None else t


def seed(tracker: TrackerContext, entries: Iterable[Wire]) -> None:
    """Rebuild the state from recent journal entries (daemon start): then `snapshot` drops what is gone."""
    for e in entries:
        with contextlib.suppress(Exception):
            apply(tracker, e)
    with tracker.lock:
        procs = scan_processes(tracker, force=True)
        for key in [
            k for k, a in tracker.agents.items() if k not in procs or (procs[k].get("started") or 0) > a.first + 5
        ]:
            del tracker.agents[key]  # exited, or its pid now belongs to a newer process
        now = tracker.clock()
        for a in tracker.agents.values():
            a.running.clear()  # nobody told us how those calls ended
            if a.state == "working" and now - (a.seen or 0) > 120:
                set_state(a, State.UNKNOWN, now)  # ...nor whether that turn is still going on


def scan_processes(tracker: TrackerContext, *, force: bool = False) -> Mapping[str, Mapping[str, Any]]:
    """Refresh process observations when the scan interval has elapsed."""
    now = time.monotonic()
    if force or now - tracker.scan_t >= tracker.scan_every:
        try:
            tracker.procs = tracker.scan(known=set(tracker.agents))
        except Exception:
            tracker.procs = {}
        tracker.scan_t = now
    return tracker.procs


def snapshot(tracker: TrackerContext, desktop: Iterable[str] = ()) -> Wire:
    """Return the historical live snapshot record."""
    now = tracker.clock()
    order = {s: i for i, s in enumerate(("waiting", "working", "idle", "unknown"))}
    with tracker.lock:
        procs = scan_processes(tracker)
        for key, p in procs.items():
            a = tracker.agents.get(key) or get_agent(tracker, key, p["kind"], now)
            a.alive, a.ended = True, None
            a.parent, a.started = p.get("parent"), p.get("started")
            a.cwd = a.cwd or p.get("cwd")
        for key, a in list(tracker.agents.items()):
            if key in procs:
                continue
            if a.seen is None:  # it came and went without a word: nothing to remember
                del tracker.agents[key]
            elif a.ended is None:
                a.ended, a.alive = now, False
                a.running.clear()
            elif now - a.ended > tracker.hold_dead:
                del tracker.agents[key]
        out = []
        for a in tracker.agents.values():
            row: Wire = {
                "key": a.key,
                "kind": a.kind,
                "pid": a.pid,
                "alive": a.alive,
                "parent": a.parent,
                "cwd": a.cwd,
                "model": a.model,
                "session": a.session,
                "state": a.state.value,
                "state_t": a.state_t,
                "started": a.started,
                "seen": a.seen,
                "prompt": a.prompt,
                "turn_t": a.turn_t,
                "last": asdict(a.last) if a.last is not None else None,
                "waiting": a.waiting,
                "counts": dict(a.counts),
            }
            live = [c for c in a.running.values() if now - c.t <= STALE_CALL_S]
            row["current"] = asdict(max(live, key=lambda c: c.t)) if live else None
            row["desktop"] = a.key in desktop
            out.append(row)
    out.sort(key=lambda a: (not a["alive"], order.get(a["state"], 9), -(a["seen"] or 0), a["key"]))
    return {"now": now, "agents": out}
