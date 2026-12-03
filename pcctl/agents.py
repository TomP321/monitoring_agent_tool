"""Live state of the AI agents on this PC: who is running, in which project, working / waiting for the user /
idle, which tool call is in progress, what the last one was, how much each one has done.

The daemon feeds a `Tracker` with every journal entry it writes (desktop operations and what the agents'
hooks report, see activity.py) plus the tool calls that are starting, and serves `snapshot()` as the `agents`
request: `pcctl agents` prints it, the panel draws it. Processes are checked against /proc, so an agent that
has not reported anything yet is listed too, and one that exited is dropped after a short while.

Standard library only; time and the process scan are injectable for tests.
"""

import threading
import time

from . import activity, agent as agent_mod, journal

STATES = ("working", "waiting", "idle", "unknown")
COUNTED = ("shell", "file", "desktop", "look", "other")
IDLE_NOTIFICATIONS = ("idle_prompt",)  # "still waiting for your next prompt": idle, not blocked
STALE_CALL_S = 6 * 3600  # a tool call "in progress" for longer than this is forgotten


def _pid(key):
    try:
        return int(str(key).rsplit(":", 1)[1])
    except (IndexError, ValueError):
        return None


class Tracker:
    def __init__(self, scan=None, clock=time.time, hold_dead=120.0, scan_every=2.0):
        self.scan = scan or agent_mod.scan
        self.clock, self.hold_dead, self.scan_every = clock, hold_dead, scan_every
        self.lock = threading.Lock()
        self.agents = {}
        self.procs, self.scan_t = {}, 0.0

    # ------------------------------------------------------------------ events
    def _get(self, key, kind, t):
        a = self.agents.get(key)
        if a is None:
            if len(self.agents) > 300:  # runaway protection: forget the oldest that are gone
                for k in [k for k, v in self.agents.items() if not v["alive"]][:100]:
                    del self.agents[k]
            a = self.agents[key] = {
                "key": key,
                "kind": kind if kind in agent_mod.KINDS else "other",
                "pid": _pid(key),
                "alive": True,
                "parent": None,
                "cwd": None,
                "model": None,
                "session": None,
                "state": "unknown",
                "state_t": t,
                "started": None,
                "first": t,
                "seen": None,
                "prompt": None,
                "turn_t": None,
                "running": {},
                "last": None,
                "waiting": None,
                "ended": None,
                "counts": dict.fromkeys(COUNTED + ("errors",), 0),
            }
        return a

    @staticmethod
    def _state(a, state, t):
        if a["state"] != state:
            a["state"], a["state_t"] = state, t
        if state != "waiting":
            a["waiting"] = None

    def apply(self, e):
        """Take note of one journal entry. Entries without an agent (manual commands) are not tracked."""
        key, kind = e.get("key"), e.get("agent")
        if not key or not kind or not isinstance(e.get("t"), (int, float)):
            return
        op, d = e.get("op"), e.get("d") if isinstance(e.get("d"), dict) else {}
        t = e["t"]
        end = t + (e.get("ms") or 0) / 1000
        with self.lock:
            a = self._get(str(key), str(kind), t)
            a["seen"] = max(a["seen"] or 0, end)
            a["first"] = min(a["first"], t)
            if a["ended"] is not None and op != "session_end":  # it spoke again: it is not gone
                a["ended"], a["alive"] = None, True
            for field in ("cwd", "session", "model"):
                if e.get(field):
                    a[field] = e[field]
            if op == "prompt":
                # A prompt may arrive in the middle of a turn: the calls in progress go on.
                auto = d.get("auto") or activity._AUTOMATIC.match(str(d.get("text") or ""))
                if not auto or a["turn_t"] is None:  # a task result is not what the user asked
                    a["prompt"], a["turn_t"] = d.get("text") or None, t
                self._state(a, "working", t)
            elif op == "turn_end":
                a["running"].clear()
                self._state(a, "idle", end)
            elif op == "session_start":
                a["model"] = d.get("model") or a["model"]
                if a["state"] == "unknown":
                    self._state(a, "idle", t)
            elif op == "session_end":
                a["running"].clear()
                a["ended"], a["alive"] = end, False
                self._state(a, "idle", end)
            elif op == "waiting":
                if d.get("type") in IDLE_NOTIFICATIONS:
                    if a["state"] != "working" or not a["running"]:
                        self._state(a, "idle", t)
                else:
                    self._state(a, "waiting", t)
                    a["waiting"] = d.get("message") or "needs your attention"
            else:
                cat = journal.category(e)
                a["counts"][cat if cat in COUNTED else "other"] += 1
                if e.get("err"):
                    a["counts"]["errors"] += 1
                a["last"] = {"op": op, "text": journal.describe(e), "t": end, "err": bool(e.get("err"))}
                self._state(a, "working", t)  # it is doing things: a turn is in progress

    def about(self, who, model=None, session=None):
        """What a hook says about its agent besides the event itself."""
        if isinstance(who, dict) and who.get("key") in self.agents and (model or session):
            with self.lock:
                a = self.agents[who["key"]]
                a["model"], a["session"] = model or a["model"], session or a["session"]

    def begin(self, who, op, text, session=None, cwd=None, call=None, t=None):
        """A tool call is starting (PreToolUse): it is what the agent is doing until `finish` is told about
        the same `call` id. Several may run at once; the most recent is shown."""
        if not isinstance(who, dict) or not who.get("key"):
            return
        t = self.clock() if t is None else t
        with self.lock:
            a = self._get(str(who["key"]), str(who.get("kind") or "other"), t)
            a["seen"] = t
            a["cwd"], a["session"] = cwd or a["cwd"], session or a["session"]
            for old in [k for k, c in a["running"].items() if t - c["t"] > STALE_CALL_S]:
                del a["running"][old]  # its end was never reported (the agent was interrupted)
            if len(a["running"]) >= 50:
                a["running"].clear()
            a["running"][str(call or f"call-{t}")] = {"op": op, "text": text, "t": t}
            self._state(a, "working", t)

    def finish(self, who, call=None, t=None):
        """A tool call ended (its journal entry, if any, comes right after). Without an id: all of them."""
        if isinstance(who, dict) and who.get("key") in self.agents:
            with self.lock:
                a = self.agents[who["key"]]
                if call is None or str(call) not in a["running"]:
                    if call is None or len(a["running"]) == 1:
                        a["running"].clear()
                else:
                    del a["running"][str(call)]
                a["seen"] = self.clock() if t is None else t

    def seed(self, entries):
        """Rebuild the state from recent journal entries (daemon start): then `snapshot` drops what is gone."""
        for e in entries:
            try:
                self.apply(e)
            except Exception:
                pass
        with self.lock:
            procs = self._procs(force=True)
            for key in [
                k for k, a in self.agents.items() if k not in procs or (procs[k].get("started") or 0) > a["first"] + 5
            ]:
                del self.agents[key]  # exited, or its pid now belongs to a newer process
            now = self.clock()
            for a in self.agents.values():
                a["running"].clear()  # nobody told us how those calls ended
                if a["state"] == "working" and now - (a["seen"] or 0) > 120:
                    self._state(a, "unknown", now)  # ...nor whether that turn is still going on

    # ------------------------------------------------------------------ reading
    def _procs(self, force=False):
        now = time.monotonic()
        if force or now - self.scan_t >= self.scan_every:
            try:
                self.procs = self.scan(known=set(self.agents))
            except Exception:
                self.procs = {}
            self.scan_t = now
        return self.procs

    def snapshot(self, desktop=()):
        """{"now", "agents": [...]}: see docs/specs/panel.md for the fields. `desktop` = keys of the agents
        that are using the screen right now."""
        now = self.clock()
        order = {s: i for i, s in enumerate(("waiting", "working", "idle", "unknown"))}
        with self.lock:
            procs = self._procs()
            for key, p in procs.items():
                a = self.agents.get(key) or self._get(key, p["kind"], now)
                a["alive"], a["ended"] = True, None
                a["parent"], a["started"] = p.get("parent"), p.get("started")
                a["cwd"] = a["cwd"] or p.get("cwd")
            for key, a in list(self.agents.items()):
                if key in procs:
                    continue
                if a["seen"] is None:  # it came and went without a word: nothing to remember
                    del self.agents[key]
                elif a["ended"] is None:
                    a["ended"], a["alive"] = now, False
                    a["running"].clear()
                elif now - a["ended"] > self.hold_dead:
                    del self.agents[key]
            out = []
            for a in self.agents.values():
                row = {k: v for k, v in a.items() if k not in ("first", "ended", "running")}
                row["counts"] = dict(a["counts"])
                live = [c for c in a["running"].values() if now - c["t"] <= STALE_CALL_S]
                row["current"] = dict(max(live, key=lambda c: c["t"])) if live else None
                row["desktop"] = a["key"] in desktop
                out.append(row)
        out.sort(key=lambda a: (not a["alive"], order.get(a["state"], 9), -(a["seen"] or 0), a["key"]))
        return {"now": now, "agents": out}


def _span(seconds):
    seconds = max(0, int(seconds))
    if seconds < 60:
        return f"{seconds} s"
    if seconds < 3600:
        return f"{seconds // 60} min"
    return f"{seconds // 3600} h {seconds % 3600 // 60:02d} min"


def format_snapshot(snap, color=False):
    """`pcctl agents`: a few lines per agent."""
    agents, now = snap.get("agents") or [], snap.get("now") or time.time()
    if not agents:
        return "No agent is running."
    paint = (lambda code, s: f"\033[{code}m{s}\033[0m") if color else (lambda code, s: s)
    colors = journal._COLORS
    states = {
        "working": ("1;32", "working"),
        "waiting": ("1;33", "WAITING FOR YOU"),
        "idle": ("2", "idle"),
        "unknown": ("2", "no news yet"),
    }
    lines = []
    for a in agents:
        code, label = states.get(a["state"], ("2", a["state"]))
        if not a.get("alive", True):
            code, label = "2", "exited"
        since = f" for {_span(now - a['state_t'])}" if a.get("state_t") and a.get("alive", True) else ""
        head = f"{paint(colors.get(a['kind'], colors['other']), a['key'].ljust(14))} {paint(code, label + since)}"
        extra = [journal.short_path(a["cwd"])] if a.get("cwd") else []
        extra += [a["model"]] if a.get("model") else []
        extra += [f"started by {a['parent']}"] if a.get("parent") else []
        extra += ["using the screen"] if a.get("desktop") else []
        lines.append(head + ("  " + " · ".join(extra) if extra else ""))
        if a["state"] == "waiting" and a.get("waiting"):
            lines.append(f"    {paint('1;33', a['waiting'])}")
        if a.get("current"):
            lines.append(f"    now   {a['current']['text']}  ({_span(now - a['current']['t'])})")
        elif a.get("last"):
            mark = paint("1;31", " ✗") if a["last"].get("err") else ""
            lines.append(f"    last  {a['last']['text']}{mark}  ({_span(now - a['last']['t'])} ago)")
        if a.get("prompt"):
            lines.append(f"    task  {journal.clip(' '.join(a['prompt'].split()), 110)}")
        c = a.get("counts") or {}
        done = [
            f"{c[k]} {one if c[k] == 1 else many}"
            for k, one, many in (
                ("shell", "command", "commands"),
                ("file", "file change", "file changes"),
                ("desktop", "desktop action", "desktop actions"),
                ("look", "look", "looks"),
                ("other", "other tool", "other tools"),
                ("errors", "failed", "failed"),
            )
            if c.get(k)
        ]
        if done:
            lines.append(paint("2", "    " + ", ".join(done)))
    return "\n".join(lines)
