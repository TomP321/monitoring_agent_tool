from __future__ import annotations

import time
from collections.abc import Sequence

from ..common import Document
from .tokens import TokenReports


def gb(n: float) -> str:
    return f"{n / 1e9:.1f} GB" if n >= 1e9 else f"{n / 1e6:.0f} MB"


class Reports(TokenReports):
    def usage_summary(
        self, since: float | None, until: float | None, step: int = 60, stores: Sequence[str] | None = None
    ) -> Document:
        """Usage of the sandbox (stores=None: of the sandbox's own container only; the tasks' containers are
        measured each on its own) and what the agents consumed in the period."""
        samples = [
            s
            for s in self.stored_lines("usage", since, [self.config.store] if stores is None else stores)
            if (since is None or s["t"] >= since) and (until is None or s["t"] <= until)
        ]
        out: Document = {"samples": len(samples)}
        if samples:
            cpu = [s.get("cpu_pct", 0) for s in samples]
            mem = [s.get("mem", 0) for s in samples]
            out.update(
                {
                    "from": samples[0]["t"] - samples[0].get("dt", 0),
                    "to": samples[-1]["t"],
                    "interval_s": round(sum(s.get("dt", 0) for s in samples) / len(samples), 1),
                    "cpus": samples[-1].get("cpus"),
                    "cpu_pct": {"avg": round(sum(cpu) / len(cpu), 1), "max": max(cpu)},
                    "cpu_cores_avg": round(sum(s.get("cpu_cores", 0) for s in samples) / len(samples), 2),
                    "mem": {"avg": int(sum(mem) / len(mem)), "max": max(mem), "limit": samples[-1].get("mem_limit")},
                    "io": {
                        "read": sum(s.get("io_r", 0) for s in samples),
                        "written": sum(s.get("io_w", 0) for s in samples),
                    },
                    "net": {
                        "received": sum(s.get("net_rx", 0) for s in samples),
                        "sent": sum(s.get("net_tx", 0) for s in samples),
                    },
                    "pids_max": max(s.get("pids", 0) for s in samples),
                }
            )
            homes = [s for s in samples if "home" in s]
            if homes:
                out["home"] = {"bytes": homes[-1]["home"], "free": homes[-1].get("home_free")}
            gs = [s["gpu"] for s in samples if s.get("gpu")]
            if gs:
                out["gpu"] = [
                    {
                        "name": gs[-1][i]["name"],
                        "util": {
                            "avg": round(sum(g[i].get("util") or 0 for g in gs if len(g) > i) / len(gs), 1),
                            "max": max(g[i].get("util") or 0 for g in gs if len(g) > i),
                        },
                        "mem_max": max(g[i].get("mem") or 0 for g in gs if len(g) > i),
                        "mem_total": gs[-1][i].get("mem_total"),
                        "power_max_w": max(g[i].get("power_w") or 0 for g in gs if len(g) > i),
                    }
                    for i in range(len(gs[-1]))
                ]
            progs: dict[str, Document] = {}
            for s in samples:
                for p in s.get("top", []):
                    g = progs.setdefault(
                        p["name"], {"name": p["name"], "cpu_s": 0.0, "rss_max": 0, "cmd": p.get("cmd")}
                    )
                    g["cpu_s"] += p.get("cpu", 0) / 100 * s.get("dt", 0)
                    g["rss_max"] = max(g["rss_max"], p.get("rss", 0))
            out["programs"] = sorted(
                ({**g, "cpu_s": round(g["cpu_s"], 1)} for g in progs.values()), key=lambda g: g["cpu_s"], reverse=True
            )[:10]
            series, bucket = [], []
            for s in samples:
                bucket.append(s)
                if s["t"] - bucket[0]["t"] >= step or s is samples[-1]:
                    dt = sum(b.get("dt", 0) for b in bucket) or 1
                    series.append(
                        {
                            "t": round(s["t"], 1),
                            "cpu_pct": round(sum(b.get("cpu_pct", 0) for b in bucket) / len(bucket), 1),
                            "mem": max(b.get("mem", 0) for b in bucket),
                            "net_rx_bps": int(sum(b.get("net_rx", 0) for b in bucket) / dt),
                            "net_tx_bps": int(sum(b.get("net_tx", 0) for b in bucket) / dt),
                            **(
                                {
                                    "gpu_util": max((b["gpu"][0].get("util") or 0) for b in bucket if b.get("gpu")),
                                    "gpu_mem": max((b["gpu"][0].get("mem") or 0) for b in bucket if b.get("gpu")),
                                }
                                if any(b.get("gpu") for b in bucket)
                                else {}
                            ),
                        }
                    )
                    bucket = []
            out["series"] = series
        rows, limits = self.agent_summary(since, until, by="model", stores=stores)
        out["agents"] = {"by_model": rows, "limits": limits}
        out["limits"] = self.limits_summary(since, until, stores)
        return out

    def usage_text(self, u: Document, since: float | None, until: float | None) -> str:
        def fmt(t: float) -> str:
            return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t))

        lines = [*self.limits_text(u.get("limits") or {}), ""]
        if not u["samples"]:
            lines.append("No usage samples in this period (is sandbox-usage running in the sandbox?).")
        else:
            mins = (u["to"] - u["from"]) / 60
            lines.append(
                f"Sandbox usage {fmt(u['from'])} -> {fmt(u['to'])}  ({mins:.0f} min, {u['samples']} samples "
                f"every {u['interval_s']:g} s)"
            )
            lines.append(
                f"  CPU        avg {u['cpu_pct']['avg']}%  max {u['cpu_pct']['max']}%  of {u['cpus']} CPUs "
                f"(avg {u['cpu_cores_avg']} cores busy)"
            )
            lim = u["mem"]["limit"]
            lines.append(
                f"  Memory     avg {gb(u['mem']['avg'])}  max {gb(u['mem']['max'])}"
                + (f"  (limit {gb(lim)})" if lim else "")
            )
            for g in u.get("gpu", []):
                lines.append(
                    f"  GPU        {g['name']}: util avg {g['util']['avg']}%  max {g['util']['max']}%,  VRAM max "
                    f"{gb(g['mem_max'])} / {gb(g['mem_total'] or 0)},  power max {g['power_max_w']:.0f} W  "
                    "(whole card, shared with the host)"
                )
            if not u.get("gpu"):
                lines.append("  GPU        none (graphics and rendering on the CPU)")
            lines.append(f"  Disk I/O   read {gb(u['io']['read'])}, written {gb(u['io']['written'])}")
            lines.append(f"  Network    received {gb(u['net']['received'])}, sent {gb(u['net']['sent'])}")
            if u.get("home"):
                lines.append(
                    f"  Home       {gb(u['home']['bytes'])} used"
                    + (f", {gb(u['home']['free'])} free" if u["home"].get("free") else "")
                )
            lines.append(f"  Processes  up to {u['pids_max']}")
            if u.get("programs"):
                lines.append("  Heaviest programs (CPU time in the period, largest memory):")
                for p in u["programs"][:8]:
                    lines.append(
                        f"    {p['name'][:22]:22} {p['cpu_s']:8.1f} s CPU   {gb(p['rss_max']):>8}   {(p.get('cmd') or '')[:70]}"
                    )
        rows, limits = u["agents"]["by_model"], u["agents"]["limits"]
        lines.append("")
        lines.extend(self.agents_text(rows, limits, by="model"))
        return "\n".join(lines) + "\n"
