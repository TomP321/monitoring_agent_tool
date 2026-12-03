"""Linux CPU, memory, temperature and process readings."""

import os
import re
from collections.abc import Iterable
from pathlib import Path

from .common import Wire, difference, number, percentage, rounded

INTERPRETER = re.compile(rb"(?:python|pypy)[\d.]*|node(?:js)?|java")
CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]+")


def read(path: str | Path, size: int = -1) -> bytes:
    """Read a sensor file, or return empty bytes on failure."""
    try:
        if size >= 0:
            fd = os.open(path, os.O_RDONLY)
            try:
                return os.read(fd, size)
            finally:
                os.close(fd)
        with Path(path).open("rb", buffering=0) as source:
            return source.read()
    except OSError:
        return b""


def cpu_ticks() -> dict[bytes, tuple[int, int]]:
    """Return total and idle CPU ticks."""
    result = {}
    for line in read("/proc/stat").splitlines():
        if not line.startswith(b"cpu"):
            break
        name, *fields = line.split()
        if len(fields) < 4:
            continue
        # Guest time is already included in user/nice.
        ticks = [int(field) for field in fields[:8]]
        result[name] = (sum(ticks), sum(ticks[3:5]))
    return result


def cpu_usage(current: tuple[int, int], previous: tuple[int, int] | None) -> float | None:
    """Compute percentage busy over a sampling interval."""
    if previous is None:
        return None
    elapsed = current[0] - previous[0]
    if elapsed <= 0:
        return None
    busy = elapsed - (current[1] - previous[1])
    return round(100 * min(elapsed, max(0, busy)) / elapsed, 1)


def memory() -> Wire:
    """Read RAM and swap counters in MiB."""
    keys = {b"MemTotal:", b"MemAvailable:", b"SwapTotal:", b"SwapFree:"}
    values = {}
    for line in read("/proc/meminfo").splitlines():
        fields = line.split()
        if len(fields) >= 2 and fields[0] in keys:
            value = number(fields[1])
            if value is not None:
                values[fields[0]] = value / 1024

    total = values.get(b"MemTotal:")
    avail = values.get(b"MemAvailable:")
    used = difference(total, avail)
    swap_total = values.get(b"SwapTotal:")
    return {
        "total_mb": rounded(total),
        "used_mb": rounded(used),
        "avail_mb": rounded(avail),
        "pct": percentage(used, total),
        "swap_used_mb": rounded(difference(swap_total, values.get(b"SwapFree:"))),
        "swap_total_mb": rounded(swap_total),
    }


def temperature_paths() -> dict[str, Path]:
    """Identify available hardware temperature sensors."""
    paths = {}
    for chip in sorted(Path("/sys/class/hwmon").glob("hwmon*")):
        driver = read(chip / "name").decode(errors="replace").strip()
        device = None
        if driver == "nvme":
            device = next((part for part in reversed(chip.resolve().parts) if re.fullmatch(r"nvme\d+", part)), None)
        for path in sorted(chip.glob("temp*_input")):
            channel = path.name.removeprefix("temp").removesuffix("_input")
            label = read(chip / f"temp{channel}_label").decode(errors="replace").strip().lower()
            if driver == "k10temp" and channel == "1":
                key = "cpu"
            elif device and channel == "1":
                key = device
            else:
                prefix = device or ("cpu" if driver == "k10temp" else driver) or chip.name
                suffix = label or (f"temp{channel}" if channel != "1" else "")
                key = re.sub(r"[^a-z0-9]+", "_", f"{prefix}_{suffix}").strip("_")
            if key in paths:
                key = f"{key}_{chip.name}"
            paths[key] = path
    return paths


def frequency_paths() -> list[tuple[Path, int]]:
    """Find CPU frequency paths weighted by affected CPUs."""
    paths = []
    for policy in Path("/sys/devices/system/cpu/cpufreq").glob("policy*"):
        weight = len(read(f"{policy}/affected_cpus").split())
        paths.append((policy / "scaling_cur_freq", weight or 1))
    return paths


def cpu_frequency(paths: list[tuple[Path, int]]) -> float | None:
    """Return weighted CPU frequency in MHz."""
    total = 0.0
    count = 0
    for path, weight in paths:
        khz = number(read(path))
        if khz is not None and khz > 0:
            total += khz * weight
            count += weight
    if count:
        return round(total / count / 1000, 1)
    mhz = [
        number(line.partition(b":")[2]) for line in read("/proc/cpuinfo").splitlines() if line.startswith(b"cpu MHz")
    ]
    available = [value for value in mhz if value is not None and value > 0]
    return round(sum(available) / len(available), 1) if available else None


def process_stat(path: str | Path) -> tuple[bytes, int, int, int] | None:
    """Read process name, ticks, start time and resident pages."""
    stat = read(path, 4096)
    end = stat.rfind(b")")
    fields = stat[end + 2 :].split(None, 22)
    if end == -1 or len(fields) <= 21:
        return None
    # After comm, fields start at state (field 3).
    return (
        stat[stat.index(b"(") + 1 : end],
        int(fields[11]) + int(fields[12]),
        int(fields[19]),
        max(0, int(fields[21])),
    )


def interpreter_target(exe: bytes, args: Iterable[bytes]) -> bytes:
    """Return the script or module name from an interpreter command line."""
    if exe == b"java":
        target = {b"-jar", b"-m", b"--module"}
        skip = {
            b"-cp",
            b"-classpath",
            b"--class-path",
            b"-p",
            b"--module-path",
            b"--add-modules",
            b"--add-opens",
            b"--add-exports",
            b"--add-reads",
            b"--limit-modules",
            b"--patch-module",
            b"--source",
        }
        inline = set()
    elif exe.startswith(b"node"):
        target = set()
        skip = {b"-r", b"--require", b"--import", b"--loader", b"--experimental-loader"}
        inline = {b"-e", b"--eval", b"-p", b"--print"}
    else:
        target = {b"-m"}
        skip = {b"-W", b"-X", b"--check-hash-based-pycs"}
        inline = {b"-c"}
    arguments = iter(args)
    for arg in arguments:
        option = arg.split(b"=", 1)[0]
        if option in inline or (exe.startswith((b"python", b"pypy")) and arg.startswith(b"-c")):
            return b""
        if arg in target or arg == b"--":
            return os.path.basename(next(arguments, b""))  # noqa: PTH119 - proc command lines are bytes
        if option in target:
            return os.path.basename(arg.split(b"=", 1)[1])  # noqa: PTH119 - proc command lines are bytes
        if arg in skip:
            next(arguments, None)
        elif not arg.startswith(b"-"):
            return os.path.basename(arg)  # noqa: PTH119 - proc command lines are bytes
    return b""


def process_name(pid: int, comm: bytes) -> str:
    """Render a bounded process label without inline interpreter source."""
    if not comm or INTERPRETER.fullmatch(comm):
        cmdline = read(f"/proc/{pid}/cmdline", 8192).rstrip(b"\0").split(b"\0")
        exe = os.path.basename(cmdline[0]) or comm  # noqa: PTH119 - proc command lines are bytes
        if INTERPRETER.fullmatch(exe):
            target = interpreter_target(exe, cmdline[1:])
            if target:
                exe += b" " + target
        comm = exe
    name = CONTROL.sub(" ", comm.decode(errors="replace")).strip() or str(pid)
    return name[:40]
