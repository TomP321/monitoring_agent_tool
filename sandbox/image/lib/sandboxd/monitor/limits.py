from __future__ import annotations

import time
from collections.abc import Sequence

from ..common import Document
from .models import LimitReading
from .records import Records

WINDOW_NAMES = {300: "five_hour", 10080: "seven_day"}
WINDOW_LABEL = {"five_hour": "5 hours", "seven_day": "week"}


class LimitReports(Records):
    def limit_readings(
        self, since: float | None = None, stores: Sequence[str] | None = None, only_tasks: set[str] | None = None
    ) -> list[LimitReading]:
        """Every reading of the subscription windows, oldest first: (t, agent, {window: {used_pct, resets_at}}).
        only_tasks: of the readings taken at a task's start and end, those of these tasks only."""
        out = []
        for e in self.stored_lines("limits", since - 7 * 86400 if since else None, stores):
            if only_tasks is not None and e.get("task") and e["task"] not in only_tasks:
                continue
            w = {k: v for k, v in e.items() if k in WINDOW_LABEL and isinstance(v, dict)}
            if w:
                out.append(LimitReading(e["t"], e.get("agent") or "claude", w))
        for r in self.stored_lines("agents", since - 7 * 86400 if since else None, stores):
            lim = r.get("limits")
            if not isinstance(lim, dict):
                continue
            w = {}
            for v in lim.values():
                if isinstance(v, dict) and v.get("used_pct") is not None:
                    name = WINDOW_NAMES.get(int(v.get("window_min") or 0), f"{v.get('window_min')}min")
                    w[name] = {"used_pct": v["used_pct"], "resets_at": v.get("resets_at")}
            if w:
                out.append(LimitReading(r["t"], r.get("agent") or "codex", w))
        return sorted(out, key=lambda x: x.t)

    def limits_summary(
        self,
        since: float | None = None,
        until: float | None = None,
        stores: Sequence[str] | None = None,
        only_tasks: set[str] | None = None,
    ) -> Document:
        """Per agent and window: the latest reading (up to `until`) and how much of the window the period used."""
        res: Document = {}
        for reading in self.limit_readings(since, stores, only_tasks):
            t, agent, windows = reading.t, reading.agent, reading.windows
            if until and t > until:
                continue
            for name, v in windows.items():
                cur = res.setdefault(agent, {}).setdefault(name, {"start": None, "start_resets": None})
                if (since and t <= since) or (
                    cur["start"] is None and since is None
                ):  # the last reading before the period: its baseline
                    cur["start"], cur["start_resets"] = v["used_pct"], v.get("resets_at")
                elif cur["start"] is None:
                    cur.setdefault("first_in_period", v["used_pct"])
                cur.update({"used_pct": v["used_pct"], "resets_at": v.get("resets_at"), "at": t})
        for agent in res.values():
            for cur in agent.values():
                base = cur["start"] if cur["start"] is not None else cur.get("first_in_period")
                if "used_pct" not in cur or base is None:
                    cur["period_used"] = None
                elif (
                    cur.get("start_resets")
                    and cur.get("resets_at")
                    and cur["start_resets"] != cur["resets_at"]
                    and cur["start"] is not None
                ):
                    cur["period_used"] = cur["used_pct"]  # the window was reset meanwhile
                else:
                    cur["period_used"] = round(cur["used_pct"] - base, 1)
        return res

    @staticmethod
    def limits_text(lim: Document, since: float | None = None) -> list[str]:
        def when(ts: float | None) -> str:
            if not ts:
                return "?"
            ts = float(ts)
            same_day = time.strftime("%Y%m%d", time.localtime(ts)) == time.strftime("%Y%m%d")
            return time.strftime("%H:%M" if same_day else "%a %d %b %H:%M", time.localtime(ts))

        lines = ["SUBSCRIPTION LIMITS (5-hour and weekly windows; latest reading, and what this period took)"]
        if not lim:
            lines.append("  no reading yet: Claude reports them when it answers a task or shows its status line,")
            lines.append("  Codex in its session files (a plan may have only one of the two windows)")
            return lines
        for agent in sorted(lim):
            first = True
            for name in sorted(lim[agent], key=lambda n: (n not in WINDOW_LABEL, n)):
                c = lim[agent][name]
                if "used_pct" not in c:
                    continue
                took = "" if c.get("period_used") is None else f"   this period: {c['period_used']:+.0f}%"
                bar = "#" * round(c["used_pct"] / 5) + "." * (20 - round(c["used_pct"] / 5))
                lines.append(
                    f"  {agent if first else '':7} {WINDOW_LABEL.get(name, name):8} [{bar}] {c['used_pct']:5.1f}% used,"
                    f" resets {when(c.get('resets_at'))}   (read {when(c.get('at'))}){took}"
                )
                first = False
        return lines
