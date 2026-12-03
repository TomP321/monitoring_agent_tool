"""State and sampling of Linux sensors."""

import os
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from . import linux
from .common import MIB, Wire, number, rounded
from .gpu import NVML, NvidiaSMI


@dataclass(init=False)
class LinuxReader:
    """State of the CPU and process-counter reader."""

    proc_interval: float
    proc_time: float | None
    proc_ticks: dict[int, tuple[int, int]]
    proc_names: dict[int, tuple[int, bytes, str]]
    top_cpu: list[Wire]
    top_mem: list[Wire]
    vram_leaders: dict[int, Wire]
    tick_rate: int
    page_mib: float
    cpu_ticks: dict[bytes, tuple[int, int]]
    frequencies: list[tuple[Path, int]]
    temperatures: dict[str, Path]
    gpu_reader: NVML | NvidiaSMI

    def __init__(self, proc_interval: float) -> None:
        self.proc_interval = proc_interval
        self.proc_time = None
        self.proc_ticks = {}
        self.proc_names = {}
        self.top_cpu = []
        self.top_mem = []
        self.vram_leaders = {}
        self.tick_rate = os.sysconf("SC_CLK_TCK")
        self.page_mib = os.sysconf("SC_PAGE_SIZE") / MIB
        self.cpu_ticks = linux.cpu_ticks()
        self.frequencies = linux.frequency_paths()
        self.temperatures = linux.temperature_paths()
        try:
            self.gpu_reader = NVML()
        except OSError:
            self.gpu_reader = NvidiaSMI()

    def __call__(self) -> Wire:
        """Read one set of sensor readings."""
        return read_snapshot(self)

    def scan_processes(self, now: float) -> None:
        """Refresh throttled process counters."""
        scan_processes(self, now)


def read_sensor[**P, T](name: str, fallback: T, read: Callable[P, T], *args: P.args, **kwargs: P.kwargs) -> T:
    """Keep the other sensor readings when one reader fails."""
    try:
        return read(*args, **kwargs)
    except Exception as error:
        print(f"perf: {name}: {error!r}", file=sys.stderr)
        return fallback


def read_snapshot(reader: LinuxReader) -> Wire:
    """Read one set of sensor readings."""
    now = time.monotonic()
    current = read_sensor("cpu ticks", {}, linux.cpu_ticks)
    usage = {key: linux.cpu_usage(ticks, reader.cpu_ticks.get(key)) for key, ticks in current.items()}
    reader.cpu_ticks = current
    if reader.proc_time is None or now - reader.proc_time >= reader.proc_interval:
        read_sensor("processes", None, reader.scan_processes, now)

    temps: dict[str, float | None] = {"cpu": None}
    for key, path in reader.temperatures.items():
        value = number(read_sensor(f"temperature {key}", b"", linux.read, path, 64))
        temps[key] = rounded(value / 1000) if value is not None else None

    gpus, gpu_memory = read_sensor("gpu", ([], {}), reader.gpu_reader.read)
    for gpu in gpus:
        temps[f"gpu{gpu['index']}"] = gpu["temp_c"]

    return {
        "ts": time.time(),
        "cpu": {
            "pct": usage.pop(b"cpu", None),
            "core_max_pct": max((pct for pct in usage.values() if pct is not None), default=None),
            "cores": len(usage) or os.cpu_count(),
            "load1": number(read_sensor("load", b"", linux.read, "/proc/loadavg").split(b" ", 1)[0]),
            "freq_mhz": read_sensor("cpu frequency", None, linux.cpu_frequency, reader.frequencies),
            "temp_c": temps.get("cpu"),
        },
        "mem": read_sensor(
            "memory",
            dict.fromkeys(("total_mb", "used_mb", "avail_mb", "pct", "swap_used_mb", "swap_total_mb")),
            linux.memory,
        ),
        "gpus": gpus,
        "temps": temps,
        "top_cpu": reader.top_cpu,
        "top_mem": reader.top_mem,
        "top_vram": read_sensor("vram processes", [], vram_processes, reader, gpu_memory),
    }


def scan_processes(reader: LinuxReader, now: float) -> None:
    """Read process counters and sort the highest consumers."""
    stats = {}
    names = {}
    rows: list[Wire] = []
    boot_ticks = time.clock_gettime(time.CLOCK_BOOTTIME) * reader.tick_rate
    elapsed_ticks = (now - reader.proc_time) * reader.tick_rate if reader.proc_time is not None else 0
    try:
        with os.scandir("/proc") as entries:
            for entry in entries:
                if not entry.name.isdecimal():
                    continue
                stat = linux.process_stat(f"{entry.path}/stat")
                if stat is None:
                    continue
                comm, ticks, started, rss = stat
                pid = int(entry.name)
                previous = reader.proc_ticks.get(pid)
                cpu: float | None
                if previous is not None and previous[0] == started and elapsed_ticks > 0:
                    cpu = 100 * max(0, ticks - previous[1]) / elapsed_ticks
                else:
                    lifetime = boot_ticks - started
                    cpu = 100 * ticks / lifetime if lifetime >= 1 else None
                stats[pid] = started, ticks
                cached = reader.proc_names.get(pid)
                if cached is not None and cached[:2] == (started, comm):
                    name = cached[2]
                else:
                    name = linux.process_name(pid, comm)
                names[pid] = started, comm, name
                rows.append(
                    {"pid": pid, "name": name, "cpu_pct": rounded(cpu), "rss_mb": round(rss * reader.page_mib, 1)}
                )
    except OSError:
        pass

    reader.proc_time = now
    reader.proc_ticks = stats
    reader.proc_names = names
    reader.top_cpu = sorted(
        (row for row in rows if row["cpu_pct"] is not None), key=lambda row: row["cpu_pct"], reverse=True
    )
    reader.top_mem = sorted(rows, key=lambda row: row["rss_mb"], reverse=True)


def vram_processes(reader: LinuxReader, gpu_memory: dict[int, dict[int, int]]) -> list[Wire]:
    """Aggregate GPU allocations by process."""
    totals: dict[int, int] = {}
    reader.vram_leaders = {}
    rows: dict[int, str] = {}

    def row(pid: int, used: int) -> Wire:
        if pid not in rows:
            name = reader.proc_names.get(pid)
            if name is not None:
                rows[pid] = name[2]
            else:
                comm = linux.read(f"/proc/{pid}/comm", 256).strip()
                rows[pid] = linux.process_name(pid, comm)
        return {"pid": pid, "name": rows[pid], "vram_mb": round(used / MIB, 1)}

    for index, processes in gpu_memory.items():
        if processes:
            leader = max(processes, key=processes.__getitem__)
            reader.vram_leaders[index] = row(leader, processes[leader])
            for pid, used in processes.items():
                totals[pid] = totals.get(pid, 0) + used
    return [row(pid, totals[pid]) for pid in sorted(totals, key=totals.__getitem__, reverse=True)]
