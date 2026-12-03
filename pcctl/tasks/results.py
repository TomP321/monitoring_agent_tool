"""Read turn results, limits, state and listing."""

import json
import os
import time
from pathlib import Path

from . import configuration
from .launcher import launcher
from .models import ID_RE, TaskError, Wire
from .storage import load, process_start, save


def turn_result(
    d: str | Path, meta: Wire, n: int, *, settings: configuration.TaskConfiguration | None = None
) -> tuple[bool, int | None, str | None, Wire]:
    """What the agent answered in turn n: (done, exit code, message, extra info)."""

    def p(name: str) -> Path:
        return Path(d) / f"turn-{n}.{name}"

    try:
        with p("exit").open(encoding="utf-8") as f:
            code = int(f.read().strip() or -1)
    except (OSError, ValueError):
        return False, None, None, {}
    info: Wire = {}
    msg = ""
    try:
        with p("out").open(encoding="utf-8", errors="replace") as f:
            out = f.read()
    except OSError:
        out = ""
    if meta["agent"] == "claude":
        doc, readings = {}, []
        for line in out.splitlines():
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if not isinstance(ev, dict):
                continue
            if ev.get("type") == "result" or ("result" in ev and "session_id" in ev):
                doc = ev
            elif ev.get("type") == "rate_limit_event":
                w = (ev.get("rate_limit_info") or {}).get("unifiedWindows")
                if w:
                    readings.append(w)
        if readings:
            info["limits"] = readings[-1]
            # the first reading stands for the start of the turn, the last for its end: what the turn took
            started = meta["turns"][n - 1].get("started") if len(meta["turns"]) >= n else None
            record_limits(p("limits"), "claude", readings[0], readings[-1], started, meta.get("id"), settings=settings)
        msg = doc.get("result") or ""
        if doc.get("session_id") and doc["session_id"] != meta.get("session"):
            meta["session"] = doc["session_id"]
            save(d, meta)
        for k in ("total_cost_usd", "num_turns", "duration_ms", "is_error", "subtype"):
            if k in doc:
                info[k] = doc[k]
        if isinstance(doc.get("usage"), dict):
            u = doc["usage"]
            info["tokens"] = {
                k: u.get(k)
                for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens", "output_tokens")
            }
    else:
        try:
            with p("msg").open(encoding="utf-8", errors="replace") as f:
                msg = f.read().strip()
        except OSError:
            pass
        for line in out.splitlines():
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if ev.get("type") == "thread.started" and ev.get("thread_id") and not meta.get("session"):
                meta["session"] = ev["thread_id"]
                save(d, meta)
            if ev.get("type") == "turn.completed" and isinstance(ev.get("usage"), dict):
                info["tokens"] = ev["usage"]
    if not msg:
        try:
            with p("err").open(encoding="utf-8", errors="replace") as f:
                err = f.read().strip()
        except OSError:
            err = ""
        msg = f"(the agent gave no answer; exit code {code})" + (f"\n{err[-3000:]}" if err else "")
    return True, code, msg, info


def limit_record(t: float, agent: str, windows: object, source: str, task: str | None = None) -> Wire:
    """Encode a subscription limit observation."""
    rec: Wire = {"t": round(t, 3), "agent": agent, "source": source}
    if task:
        rec["task"] = task
    for name, minutes in (("five_hour", 300), ("seven_day", 10080)):
        w = windows.get(name) if isinstance(windows, dict) else None
        if isinstance(w, dict) and w.get("utilization") is not None:
            u = float(w["utilization"])
            rec[name] = {
                "used_pct": round(u * 100 if u <= 1.0 else u, 1),
                "resets_at": w.get("resetsAt"),
                "window_min": minutes,
            }
    return rec


def record_limits(
    marker: Path,
    agent: str,
    first: object,
    last: object,
    started: float | None = None,
    task: str | None = None,
    *,
    settings: configuration.TaskConfiguration | None = None,
) -> None:
    """Save a turn's first and last subscription observations once."""
    settings = settings or configuration.read()
    if marker.exists():
        return
    recs = [limit_record(started, agent, first, "task-start", task)] if started else []
    recs.append(limit_record(time.time(), agent, last, "task-end", task))
    try:
        settings.limits.parent.mkdir(parents=True, exist_ok=True)
        with settings.limits.open("a", encoding="utf-8") as f:
            f.write("".join(json.dumps(r) + "\n" for r in recs))
        marker.write_text("")
    except OSError:
        pass


def state(d: str | Path, meta: Wire, *, settings: configuration.TaskConfiguration | None = None) -> Wire:
    """Report the current turn status from its files or the launcher."""
    settings = settings or configuration.read()
    n = len(meta["turns"])
    if not n:
        return {"turn": 0, "running": False}
    done, code, unused_message, unused_info = turn_result(d, meta, n, settings=settings)
    if not done and meta["turns"][-1].get("exec"):  # in a container of its own: ask the launcher
        try:
            turn = launcher("GET", f"/task/{meta['id']}", timeout=20, settings=settings).get("turn") or {}
        except TaskError:
            return {"turn": n, "running": True}  # cannot tell: it is not declared lost for that
        if turn.get("exec") == meta["turns"][-1]["exec"] and not turn.get("running"):
            done, code, unused_message, unused_info = turn_result(
                d, meta, n, settings=settings
            )  # it may have ended in between
            if not done:
                return {"turn": n, "running": False, "lost": True}
        return {"turn": n, "running": not done, "exit": code}
    if not done:
        turn = meta["turns"][-1]
        pid = turn.get("pid")
        alive = False
        if pid:
            try:
                os.kill(pid, 0)
                if "pid_start" in turn:
                    started = process_start(pid)
                    alive = started is not None and started == turn["pid_start"]
                else:
                    alive = True
            except OSError:
                alive = False
        if not alive:  # killed, or the machine restarted under it
            return {"turn": n, "running": False, "lost": True}
    return {"turn": n, "running": not done, "exit": code}


def summary(d: str | Path, meta: Wire, *, settings: configuration.TaskConfiguration | None = None) -> str:
    """Format one task listing line."""
    st = state(d, meta, settings=settings)
    t = meta["turns"][-1] if meta["turns"] else {}
    age = time.time() - t.get("started", time.time())
    status = (
        "working"
        if st["running"]
        else "lost (the agent stopped without answering)"
        if st.get("lost")
        else "done"
        if st.get("exit") == 0
        else f"ended with exit code {st.get('exit')}"
    )
    return (
        f"{meta['id']}  {meta['agent']}{'/' + meta['model'] if meta.get('model') else ''}  "
        f"message {st['turn']}: {status}, {age:.0f} s ago  — {t.get('message', '')[:80]!r}"
    )


def listing(limit: int = 30, *, settings: configuration.TaskConfiguration | None = None) -> str:
    """List the newest tasks."""
    settings = settings or configuration.read()
    try:
        ids = sorted((n for n in [p.name for p in settings.root.iterdir()] if ID_RE.match(n)), reverse=True)[:limit]
    except OSError:
        ids = []
    lines = []
    for tid in ids:
        d = settings.root / tid
        try:
            lines.append(summary(d, load(d), settings=settings))
        except (OSError, ValueError, KeyError):
            continue
    return "\n".join(lines) or "No tasks yet."
