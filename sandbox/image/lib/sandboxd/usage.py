"""Resource usage sampling and reports."""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from .common import Document
from .configuration import UsageConfig as Config
from .records import UsageSample

HOME_EVERY = 300
ROTATE_AT = 20 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class Sample:
    """One resource counter sample."""

    t: float
    cpu: int | None
    io: tuple[int, int]
    net: tuple[int, int]
    procs: dict[int, tuple[str, int, int]]


def read(path: Path, default: str = "") -> str:
    """Read a record or file."""
    try:
        with path.open(encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return default


def kv(path: Path) -> dict[str, int]:
    """Read key-value integer counters."""
    out = {}
    for line in read(path).splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].isdigit():
            out[parts[0]] = int(parts[1])
    return out


def gpus() -> list[Document] | None:
    """Read available GPU counters."""
    exe = shutil.which("nvidia-smi")
    if not exe:
        return None
    try:
        r = subprocess.run(
            [
                exe,
                "--query-gpu=name,utilization.gpu,memory.used,memory.total,power.draw,temperature.gpu",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode != 0:
        return None
    out = []
    for line in r.stdout.strip().splitlines():
        f = [x.strip() for x in line.split(",")]
        if len(f) < 6:
            continue

        def num(x: str) -> float | None:
            """Parse an optional numeric field."""
            try:
                return float(x)
            except ValueError:
                return None

        out.append(
            {
                "name": f[0],
                "util": num(f[1]),
                "mem": int(num(f[2]) or 0) * 1024 * 1024,
                "mem_total": int(num(f[3]) or 0) * 1024 * 1024,
                "power_w": num(f[4]),
                "temp": num(f[5]),
            }
        )
    return out or None


def cpus_available(config: Config) -> float:
    """Determine the available CPU quota."""
    quota = read(config.cg / "cpu.max").split()
    if len(quota) == 2 and quota[0] != "max":
        return round(int(quota[0]) / int(quota[1]), 2)
    try:
        return len(os.sched_getaffinity(0))
    except OSError:
        return os.cpu_count() or 1


def cpu_usec(config: Config) -> int | None:
    """Read cumulative CPU usage."""
    return kv(config.cg / "cpu.stat").get("usage_usec")


def memory(config: Config) -> Document:
    """Read the memory counters."""
    cur = read(config.cg / "memory.current").strip()
    mx = read(config.cg / "memory.max").strip()
    st = kv(config.cg / "memory.stat")
    mi: dict[str, int] = {}
    for line in read(config.proc / "meminfo").splitlines():
        name, unused_separator, rest = line.partition(":")
        fields = rest.split()
        if fields:
            with contextlib.suppress(ValueError):
                mi[name] = int(fields[0]) * 1024
    if not cur.isdigit():
        return {"mem": mi.get("MemTotal", 0) - mi.get("MemAvailable", 0), "mem_limit": mi.get("MemTotal")}
    total = mi.get("MemTotal")
    used = int(cur) - st.get("inactive_file", 0)
    return {"mem": max(used, 0), "mem_cache": st.get("file", 0), "mem_limit": int(mx) if mx.isdigit() else total}


def io_bytes(config: Config) -> tuple[int, int]:
    """Read cumulative disk I/O counters."""
    r = w = 0
    for line in read(config.cg / "io.stat").splitlines():
        for item in line.split()[1:]:
            k, unused_separator, v = item.partition("=")
            if k == "rbytes":
                r += int(v)
            elif k == "wbytes":
                w += int(v)
    return r, w


def net_bytes(config: Config) -> tuple[int, int]:
    """Read cumulative network counters."""
    rx = tx = 0
    for line in read(config.proc / "net" / "dev").splitlines()[2:]:
        name, unused_separator, rest = line.partition(":")
        if name.strip() == "lo":
            continue
        f = rest.split()
        if len(f) >= 9:
            rx += int(f[0])
            tx += int(f[8])
    return rx, tx


def processes(config: Config) -> dict[int, tuple[str, int, int]]:
    """Read process names, CPU ticks and resident memory."""
    procs = {}
    for entry in config.proc.iterdir():
        pid = entry.name
        if not pid.isdigit():
            continue
        stat = read(config.proc / str(pid) / "stat")
        if ")" not in stat:
            continue
        name = stat[stat.find("(") + 1 : stat.rfind(")")]
        f = stat[stat.rfind(")") + 2 :].split()
        try:
            ticks = int(f[11]) + int(f[12])
            rss = int(f[21]) * config.page
        except (IndexError, ValueError):
            continue
        procs[int(pid)] = (name, ticks, rss)
    return procs


def cmdline(config: Config, pid: int) -> str:
    """Read the process command line."""
    raw = read(config.proc / str(pid) / "cmdline").replace("\0", " ").strip()
    return raw[:160]


def home_size(config: Config) -> int:
    """Measure the home directory disk usage."""
    total = 0
    for root, unused_dirs, files in os.walk(config.home, onerror=lambda e: None):
        for n in files:
            with contextlib.suppress(OSError):
                total += (Path(root) / n).lstat().st_blocks * 512
    return total


def write_sample(config: Config, rec: UsageSample) -> None:
    """Append a resource usage sample."""
    (config.out.parent).mkdir(exist_ok=True, parents=True)
    try:
        if config.out.stat().st_size > ROTATE_AT:
            config.out.replace(config.out.with_name(config.out.name + ".1"))
    except OSError:
        pass
    with config.out.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec.document(), separators=(",", ":")) + "\n")


def serve(config: Config) -> None:
    """Run the service with the supplied state."""
    if not config.enabled:
        print("usage sampling switched off (SANDBOX_USAGE=0)", flush=True)
        while True:
            time.sleep(3600)
    print(f"usage: sampling every {config.interval:g} s -> {config.out}", flush=True)
    prev = None
    next_home = 0.0
    while True:
        t = time.time()
        now = Sample(t, cpu_usec(config), io_bytes(config), net_bytes(config), processes(config))
        if prev is not None:
            dt = t - prev.t
            cpus = cpus_available(config)
            cpu_cores = cpu_pct = None
            if now.cpu is not None and prev.cpu is not None:
                cores = (now.cpu - prev.cpu) / 1e6 / dt
                cpu_cores, cpu_pct = round(cores, 3), round(100 * cores / cpus, 1)
            memory_sample = memory(config)
            io_r, io_w = (max(0, a - b) for a, b in zip(now.io, prev.io, strict=False))
            net_rx, net_tx = (max(0, a - b) for a, b in zip(now.net, prev.net, strict=False))
            heavy = []
            for pid, (name, ticks, rss) in now.procs.items():
                old = prev.procs.get(pid)
                if old and old[0] == name:
                    pct = 100 * (ticks - old[1]) / config.tick / dt
                    heavy.append((pct, rss, pid, name))
            heavy.sort(reverse=True)
            by_rss = sorted(heavy, key=lambda h: h[1], reverse=True)[:2]
            keep = {h[2]: h for h in heavy[: config.top] + by_rss}
            top = [
                {"pid": pid, "name": name, "cpu": round(pct, 1), "rss": rss, "cmd": cmdline(config, pid)}
                for pct, rss, pid, name in sorted(keep.values(), reverse=True)
            ]
            gpu = gpus()
            home = home_free = None
            if t >= next_home:
                home = home_size(config)
                home_free = shutil.disk_usage(config.home).free
                next_home = t + HOME_EVERY
            rec = UsageSample(
                round(t, 3),
                round(dt, 2),
                cpus,
                cpu_cores,
                cpu_pct,
                memory_sample,
                io_r,
                io_w,
                net_rx,
                net_tx,
                len(now.procs),
                top,
                gpu,
                home,
                home_free,
            )
            try:
                write_sample(config, rec)
            except OSError as e:
                print(f"usage: cannot write {config.out}: {e}", flush=True)
        prev = now
        time.sleep(max(0.2, config.interval - (time.time() - t)))


def main() -> None:
    """Run the command."""
    with contextlib.suppress(KeyboardInterrupt):
        serve(Config.from_env())
