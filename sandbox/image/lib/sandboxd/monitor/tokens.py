import json
import time
from collections.abc import Sequence
from pathlib import Path
from typing import cast

from ..common import Document
from .limits import LimitReports


def tok(n: float) -> str:
    return f"{n / 1e6:.2f}M" if n >= 1e6 else f"{n / 1e3:.1f}k" if n >= 1e3 else str(n)


class TokenReports(LimitReports):
    def load_prices(self) -> dict[str, Document]:
        try:
            with Path(self.config.prices).open(encoding="utf-8") as f:
                doc = json.load(f)
            return {k: v for k, v in doc.items() if isinstance(v, dict)}
        except (OSError, ValueError):
            return {}

    @staticmethod
    def price_of(model: object, prices: dict[str, Document]) -> Document | None:
        m = str(model or "")
        keys = [k for k in prices if m.startswith(k)]
        return prices[max(keys, key=len)] if keys else None

    def cost(self, r: Document, prices: dict[str, Document]) -> float | None:
        p = self.price_of(r.get("model"), prices)
        if not p:
            return None
        w1h = p.get("cache_write_1h", p.get("input", 0) * 2)
        w5m = p.get("cache_write_5m", p.get("input", 0) * 1.25)
        return cast(
            float,
            (
                r.get("input", 0) * p.get("input", 0)
                + r.get("output", 0) * p.get("output", 0)
                + r.get("cache_read", 0) * p.get("cache_read", p.get("input", 0) * 0.1)
                + r.get("cache_write_5m", 0) * w5m
                + r.get("cache_write_1h", 0) * w1h
            )
            / 1e6,
        )

    def agent_summary(
        self, since: float | None, until: float | None, by: str = "session", stores: Sequence[str] | None = None
    ) -> tuple[list[Document], Document]:
        prices = self.load_prices()
        groups: dict[tuple[object, object, object], Document] = {}
        limits: Document = {}
        for r in self.stored_lines("agents", since, stores):
            if (since and r["t"] < since) or (until and r["t"] > until):
                continue
            key = (r.get("agent"), r.get("session") if by == "session" else None, r.get("model"))
            g = groups.setdefault(
                key,
                {
                    "agent": key[0],
                    "session": key[1],
                    "model": key[2],
                    "requests": 0,
                    "input": 0,
                    "cache_read": 0,
                    "cache_write": 0,
                    "output": 0,
                    "cost_usd": 0.0,
                    "priced": True,
                    "first": r["t"],
                    "last": r["t"],
                },
            )
            g["requests"] += 1
            for k in ("input", "cache_read", "output"):
                g[k] += r.get(k, 0)
            g["cache_write"] += r.get("cache_write_5m", 0) + r.get("cache_write_1h", 0)
            c = self.cost(r, prices)
            if c is None:
                g["priced"] = False
            else:
                g["cost_usd"] += c
            g["first"], g["last"] = min(g["first"], r["t"]), max(g["last"], r["t"])
            if r.get("limits"):
                limits[cast(str, r.get("agent"))] = {"at": r["t"], **r["limits"]}
        rows = sorted(groups.values(), key=lambda g: g["first"])
        for g in rows:
            g["tokens"] = g["input"] + g["cache_read"] + g["cache_write"] + g["output"]
            g["cost_usd"] = round(g["cost_usd"], 4) if g["priced"] else None
        return rows, limits

    @staticmethod
    def agents_text(rows: list[Document], limits: Document, by: str = "session") -> list[str]:
        def fmt(t: float) -> str:
            return time.strftime("%m-%d %H:%M", time.localtime(t))

        if not rows:
            return ["Agents: no model requests recorded in this period."]
        out = ["Agents (tokens; cost estimated at API prices, see prices.json):"]
        head = (
            f"  {'agent':7} {'model':24} "
            + (f"{'session':14} " if by == "session" else "")
            + f"{'from':11} {'to':11} {'req':>5} {'input':>8} {'cache rd':>9} {'cache wr':>9} {'output':>8} {'est. $':>9}"
        )
        out.append(head)
        tot = {"requests": 0, "tokens": 0, "cost": 0.0, "unpriced": False}
        for g in rows:
            c = f"{g['cost_usd']:.2f}" if g["cost_usd"] is not None else "n/a"
            out.append(
                f"  {g['agent']:7} {str(g['model'])[:24]:24} "
                + (f"{str(g['session'])[:14]:14} " if by == "session" else "")
                + f"{fmt(g['first']):11} {fmt(g['last']):11} {g['requests']:5} {tok(g['input']):>8} {tok(g['cache_read']):>9} "
                f"{tok(g['cache_write']):>9} {tok(g['output']):>8} {c:>9}"
            )
            tot["requests"] += g["requests"]
            tot["tokens"] += g["tokens"]
            if g["cost_usd"] is None:
                tot["unpriced"] = True
            else:
                tot["cost"] += g["cost_usd"]
        out.append(
            f"  total: {tot['requests']} requests, {tok(tot['tokens'])} tokens, about ${tot['cost']:.2f}"
            + ("  (models without a price in prices.json are not counted)" if tot["unpriced"] else "")
        )
        for agent, lim in limits.items():
            parts = [
                f"{k}: {v.get('used_pct')}% used of the {round((v.get('window_min') or 0) / 60)}h window"
                for k, v in lim.items()
                if isinstance(v, dict)
            ]
            if parts:
                out.append(f"  {agent} plan limits at {fmt(lim['at'])}: " + "; ".join(parts))
        return out
