"""How much of the machine the sandbox uses, sampled all the time.

Every few seconds one line goes to ~/.local/state/sandbox/usage.jsonl with what this container uses, read from
its own cgroup (so the numbers are the sandbox's, not the host's): CPU, memory, disk I/O, network, number of
processes, the heaviest programs, and the graphics card when there is one (nvidia-smi: the whole card, which
the sandbox may share). The size of the home directory is added every few minutes. The monitor container
copies the file out of the agents' reach, like the journal (see sandbox-monitor: /monitor/usage).

    SANDBOX_USAGE            1    0 = no sampling
    SANDBOX_USAGE_INTERVAL_S 5    seconds between samples
    SANDBOX_USAGE_TOP        5    heaviest programs kept per sample
"""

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
from .records import UsageSample


@dataclass(frozen=True, slots=True)
class Config:
    home: Path
    out: Path
    interval: float
    top: int
    cg: Path
    tick: int
    page: int

    enabled: bool
    proc: Path = Path("/proc")

    @classmethod
    def from_env(cls) -> Config:
        env = dict(os.environ)
        home = Path("~").expanduser()
        out = home / ".local/state/sandbox/usage.jsonl"
        interval = max(1.0, float(env.get("SANDBOX_USAGE_INTERVAL_S") or 5))
        top = int(env.get("SANDBOX_USAGE_TOP") or 5)
        cg = Path("/sys/fs/cgroup")
        tick = os.sysconf("SC_CLK_TCK")
        page = os.sysconf("SC_PAGE_SIZE")
        return cls(
            home=home,
            out=out,
            interval=interval,
            top=top,
            cg=cg,
            tick=tick,
            page=page,
            enabled=(env.get("SANDBOX_USAGE") or "1").lower() not in ("0", "false", "no", "off"),
        )


HOME_EVERY = 300
ROTATE_AT = 20 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class Sample:
    t: float
    cpu: int | None
    io: tuple[int, int]
    net: tuple[int, int]
    procs: dict[int, tuple[str, int, int]]


def read(path: Path, default: str = "") -> str:
    try:
        with path.open(encoding="utf-8") as f:
            return f.read()
    except OSError:
        return default


def kv(path: Path) -> dict[str, int]:
    out = {}
    for line in read(path).splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].isdigit():
            out[parts[0]] = int(parts[1])
    return out


def gpus() -> list[Document] | None:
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


class Sampler:
    def __init__(self, config: Config) -> None:
        self.config = config

    def cpus_available(self) -> float:
        """CPUs the container may use: its quota (cpu.max) if it has one, else the CPUs it may run on."""
        quota = read(self.config.cg / "cpu.max").split()
        if len(quota) == 2 and quota[0] != "max":
            return round(int(quota[0]) / int(quota[1]), 2)
        try:
            return len(os.sched_getaffinity(0))
        except OSError:
            return os.cpu_count() or 1

    def cpu_usec(self) -> int | None:
        return kv(self.config.cg / "cpu.stat").get("usage_usec")

    def memory(self) -> Document:
        cur = read(self.config.cg / "memory.current").strip()
        mx = read(self.config.cg / "memory.max").strip()
        st = kv(self.config.cg / "memory.stat")
        if not cur.isdigit():  # no cgroup v2: the whole machine
            mi = {
                line.split(":")[0]: int(line.split()[1]) * 1024
                for line in read(self.config.proc / "meminfo").splitlines()
                if line.split()[1:2]
            }
            return {"mem": mi.get("MemTotal", 0) - mi.get("MemAvailable", 0), "mem_limit": mi.get("MemTotal")}
        total = int(read(self.config.proc / "meminfo").split()[1]) * 1024
        used = int(cur) - st.get("inactive_file", 0)  # what `docker stats` shows: without reclaimable cache
        return {"mem": max(used, 0), "mem_cache": st.get("file", 0), "mem_limit": int(mx) if mx.isdigit() else total}

    def io_bytes(self) -> tuple[int, int]:
        r = w = 0
        for line in read(self.config.cg / "io.stat").splitlines():
            for item in line.split()[1:]:
                k, _, v = item.partition("=")
                if k == "rbytes":
                    r += int(v)
                elif k == "wbytes":
                    w += int(v)
        return r, w

    def net_bytes(self) -> tuple[int, int]:
        rx = tx = 0
        for line in read(self.config.proc / "net" / "dev").splitlines()[2:]:
            name, _, rest = line.partition(":")
            if name.strip() == "lo":
                continue
            f = rest.split()
            if len(f) >= 9:
                rx += int(f[0])
                tx += int(f[8])
        return rx, tx

    def processes(self) -> dict[int, tuple[str, int, int]]:
        """{pid: (name, cpu ticks, rss bytes, command line)} of every process of the container."""
        procs = {}
        for entry in self.config.proc.iterdir():
            pid = entry.name
            if not pid.isdigit():
                continue
            stat = read(self.config.proc / str(pid) / "stat")
            if ")" not in stat:
                continue
            name = stat[stat.find("(") + 1 : stat.rfind(")")]
            f = stat[stat.rfind(")") + 2 :].split()
            try:
                ticks = int(f[11]) + int(f[12])
                rss = int(f[21]) * self.config.page
            except (IndexError, ValueError):
                continue
            procs[int(pid)] = (name, ticks, rss)
        return procs

    def cmdline(self, pid: int) -> str:
        raw = read(self.config.proc / str(pid) / "cmdline").replace("\0", " ").strip()
        return raw[:160]

    def home_size(self) -> int:
        total = 0
        for root, _dirs, files in os.walk(self.config.home, onerror=lambda e: None):
            for n in files:
                with contextlib.suppress(OSError):
                    total += (Path(root) / n).lstat().st_blocks * 512
        return total

    def write(self, rec: UsageSample) -> None:
        (self.config.out.parent).mkdir(exist_ok=True, parents=True)
        try:
            if self.config.out.stat().st_size > ROTATE_AT:
                self.config.out.replace(self.config.out.with_name(self.config.out.name + ".1"))
        except OSError:
            pass
        with self.config.out.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec.document(), separators=(",", ":")) + "\n")

    def main(self) -> None:
        if not self.config.enabled:
            print("usage sampling switched off (SANDBOX_USAGE=0)", flush=True)
            while True:
                time.sleep(3600)
        print(f"usage: sampling every {self.config.interval:g} s -> {self.config.out}", flush=True)
        prev = None
        next_home = 0.0
        while True:
            t = time.time()
            now = Sample(t, self.cpu_usec(), self.io_bytes(), self.net_bytes(), self.processes())
            if prev is not None:
                dt = t - prev.t
                cpus = self.cpus_available()
                cpu_cores = cpu_pct = None
                if now.cpu is not None and prev.cpu is not None:
                    cores = (now.cpu - prev.cpu) / 1e6 / dt
                    cpu_cores, cpu_pct = round(cores, 3), round(100 * cores / cpus, 1)
                memory = self.memory()
                io_r, io_w = (max(0, a - b) for a, b in zip(now.io, prev.io, strict=False))
                net_rx, net_tx = (max(0, a - b) for a, b in zip(now.net, prev.net, strict=False))
                heavy = []
                for pid, (name, ticks, rss) in now.procs.items():
                    old = prev.procs.get(pid)
                    if old and old[0] == name:
                        pct = 100 * (ticks - old[1]) / self.config.tick / dt  # of one CPU, like top
                        heavy.append((pct, rss, pid, name))
                heavy.sort(reverse=True)
                by_rss = sorted(heavy, key=lambda h: h[1], reverse=True)[:2]
                keep = {h[2]: h for h in heavy[: self.config.top] + by_rss}
                top = [
                    {"pid": pid, "name": name, "cpu": round(pct, 1), "rss": rss, "cmd": self.cmdline(pid)}
                    for pct, rss, pid, name in sorted(keep.values(), reverse=True)
                ]
                gpu = gpus()
                home = home_free = None
                if t >= next_home:
                    home = self.home_size()
                    home_free = shutil.disk_usage(self.config.home).free
                    next_home = t + HOME_EVERY
                rec = UsageSample(
                    round(t, 3),
                    round(dt, 2),
                    cpus,
                    cpu_cores,
                    cpu_pct,
                    memory,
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
                    self.write(rec)
                except OSError as e:
                    print(f"usage: cannot write {self.config.out}: {e}", flush=True)
            prev = now
            time.sleep(max(0.2, self.config.interval - (time.time() - t)))


def main() -> None:
    with contextlib.suppress(KeyboardInterrupt):
        Sampler(Config.from_env()).main()
