"""Low-overhead performance sampling for Linux."""

import argparse
from collections import OrderedDict, deque
from copy import deepcopy
import csv
import ctypes as ct
import glob
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import threading
import time
import weakref


DEFAULT_THRESHOLDS = {
    "ram_delta_mb": 2048,
    "ram_pct": (85, 95),
    "ram_hysteresis_pct": 3,
    "swap_delta_mb": 1024,
    "vram_delta_mb": 1024,
    "vram_pct": (90,),
    "cpu_delta_pct": 25,
    "cpu_pct": (90,),
    "gpu_util_delta_pct": 50,
    "temp_delta_c": 15,
    "temp_c": (80, 90),
    "nvme_temp_c": (70,),
}

_MIB = 1024**2
_SMOOTH_SECONDS = 10
_EVENT_DELTA_SECONDS = 60
_TOP_KEYS = ("top_cpu", "top_mem", "top_vram")
_HISTORY_KEYS = (
    "ts",
    "cpu_pct",
    "mem_used_mb",
    "gpu_util_pct",
    "vram_used_mb",
    "cpu_temp_c",
    "gpu_temp_c",
)
_NVME_SENSOR = re.compile(r"nvme\d+(?:_.*)?")
_INTERPRETER = re.compile(rb"(?:python|pypy)[\d.]*|node(?:js)?|java")
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]+")


def _read(path, size=-1):
    try:
        if size >= 0:
            fd = os.open(path, os.O_RDONLY)
            try:
                return os.read(fd, size)
            finally:
                os.close(fd)
        with open(path, "rb", buffering=0) as source:
            return source.read()
    except OSError:
        return b""


def _number(value):
    try:
        number = float(value)
        return number if math.isfinite(number) else None
    except (ValueError, TypeError):
        return None


def _rounded(value, digits=1):
    return None if value is None else round(value, digits)


def _difference(total, available):
    return None if total is None or available is None else max(0, total - available)


def _percentage(amount, total):
    return _rounded(100 * amount / total) if amount is not None and total else None


def _cpu_ticks():
    result = {}
    for line in _read("/proc/stat").splitlines():
        if not line.startswith(b"cpu"):
            break
        name, *fields = line.split()
        if len(fields) < 4:
            continue
        # Guest time is already included in user/nice.
        ticks = [int(field) for field in fields[:8]]
        result[name] = (sum(ticks), sum(ticks[3:5]))
    return result


def _cpu_usage(current, previous):
    if previous is None:
        return None
    elapsed = current[0] - previous[0]
    if elapsed <= 0:
        return None
    busy = elapsed - (current[1] - previous[1])
    return round(100 * min(elapsed, max(0, busy)) / elapsed, 1)


def _memory():
    keys = {b"MemTotal:", b"MemAvailable:", b"SwapTotal:", b"SwapFree:"}
    values = {}
    for line in _read("/proc/meminfo").splitlines():
        fields = line.split()
        if len(fields) >= 2 and fields[0] in keys:
            value = _number(fields[1])
            if value is not None:
                values[fields[0]] = value / 1024

    total = values.get(b"MemTotal:")
    avail = values.get(b"MemAvailable:")
    used = _difference(total, avail)
    swap_total = values.get(b"SwapTotal:")
    return {
        "total_mb": _rounded(total),
        "used_mb": _rounded(used),
        "avail_mb": _rounded(avail),
        "pct": _percentage(used, total),
        "swap_used_mb": _rounded(_difference(swap_total, values.get(b"SwapFree:"))),
        "swap_total_mb": _rounded(swap_total),
    }


def _temperature_paths():
    paths = {}
    for chip in sorted(Path("/sys/class/hwmon").glob("hwmon*")):
        driver = _read(chip / "name").decode(errors="replace").strip()
        device = None
        if driver == "nvme":
            device = next((part for part in reversed(chip.resolve().parts) if re.fullmatch(r"nvme\d+", part)), None)
        for path in sorted(chip.glob("temp*_input")):
            channel = path.name.removeprefix("temp").removesuffix("_input")
            label = _read(chip / f"temp{channel}_label").decode(errors="replace").strip().lower()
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


def _frequency_paths():
    paths = []
    for policy in glob.glob("/sys/devices/system/cpu/cpufreq/policy*"):
        weight = len(_read(f"{policy}/affected_cpus").split())
        paths.append((f"{policy}/scaling_cur_freq", weight or 1))
    return paths


def _cpu_frequency(paths):
    total = count = 0
    for path, weight in paths:
        khz = _number(_read(path))
        if khz is not None and khz > 0:
            total += khz * weight
            count += weight
    if count:
        return round(total / count / 1000, 1)
    mhz = [
        _number(line.partition(b":")[2]) for line in _read("/proc/cpuinfo").splitlines() if line.startswith(b"cpu MHz")
    ]
    available = [value for value in mhz if value is not None and value > 0]
    return round(sum(available) / len(available), 1) if available else None


def _process_stat(path):
    stat = _read(path, 4096)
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


def _interpreter_target(exe, args):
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
    args = iter(args)
    for arg in args:
        option = arg.split(b"=", 1)[0]
        if option in inline or (exe.startswith((b"python", b"pypy")) and arg.startswith(b"-c")):
            return b""
        if arg in target or arg == b"--":
            return os.path.basename(next(args, b""))
        if option in target:
            return os.path.basename(arg.split(b"=", 1)[1])
        if arg in skip:
            next(args, None)
        elif not arg.startswith(b"-"):
            return os.path.basename(arg)
    return b""


def _process_name(pid, comm):
    if not comm or _INTERPRETER.fullmatch(comm):
        cmdline = _read(f"/proc/{pid}/cmdline", 8192).rstrip(b"\0").split(b"\0")
        exe = os.path.basename(cmdline[0]) or comm
        if _INTERPRETER.fullmatch(exe):
            target = _interpreter_target(exe, cmdline[1:])
            if target:
                exe += b" " + target
        comm = exe
    name = _CONTROL.sub(" ", comm.decode(errors="replace")).strip() or str(pid)
    return name[:40]


class _Utilization(ct.Structure):
    _fields_ = [("gpu", ct.c_uint), ("memory", ct.c_uint)]


class _Memory(ct.Structure):
    _fields_ = [(key, ct.c_ulonglong) for key in ("total", "free", "used")]


class _ProcessInfoV1(ct.Structure):
    _fields_ = [("pid", ct.c_uint), ("used_gpu_memory", ct.c_ulonglong)]


class _ProcessInfo(ct.Structure):
    _fields_ = _ProcessInfoV1._fields_ + [
        ("gpu_instance_id", ct.c_uint),
        ("compute_instance_id", ct.c_uint),
    ]


def _gpu(index, name, util, used, total, temp, power, fan):
    return {
        "index": index,
        "name": name,
        "util_pct": _rounded(util),
        "vram_used_mb": _rounded(used),
        "vram_total_mb": _rounded(total),
        "vram_pct": _percentage(used, total),
        "temp_c": _rounded(temp),
        "power_w": _rounded(power),
        "fan_pct": _rounded(fan),
    }


class _NVML:
    _INSUFFICIENT_SIZE = 7
    _UNKNOWN_MEMORY = ct.c_ulonglong(-1).value

    def __init__(self):
        library = ct.CDLL("libnvidia-ml.so.1")

        def bind(names, *argtypes):
            for name in names.split():
                function = getattr(library, "nvml" + name, None)
                if function is not None:
                    function.argtypes = argtypes
                    function.restype = ct.c_int
                    return function
            return None

        init = bind("Init_v2 Init")
        shutdown = bind("Shutdown")
        count = bind("DeviceGetCount_v2 DeviceGetCount", ct.POINTER(ct.c_uint))
        handle = bind("DeviceGetHandleByIndex_v2 DeviceGetHandleByIndex", ct.c_uint, ct.POINTER(ct.c_void_p))
        if not all((init, shutdown, count, handle)) or init() != 0:
            raise OSError("NVML initialization failed")
        close = weakref.finalize(self, shutdown)
        n_devices = ct.c_uint()
        if count(ct.byref(n_devices)) != 0:
            close()
            raise OSError("NVML device enumeration failed")

        device_type = ct.c_void_p
        name = bind("DeviceGetName", device_type, ct.c_char_p, ct.c_uint)
        self._util = bind("DeviceGetUtilizationRates", device_type, ct.POINTER(_Utilization))
        self._memory = bind("DeviceGetMemoryInfo", device_type, ct.POINTER(_Memory))
        self._temp = bind("DeviceGetTemperature", device_type, ct.c_uint, ct.POINTER(ct.c_uint))
        self._power = bind("DeviceGetPowerUsage", device_type, ct.POINTER(ct.c_uint))
        self._fan = bind("DeviceGetFanSpeed", device_type, ct.POINTER(ct.c_uint))

        self._process_queries = []
        for kind in ("Compute", "Graphics"):
            symbol = f"DeviceGet{kind}RunningProcesses"
            for names, info_type in ((f"{symbol}_v3 {symbol}_v2", _ProcessInfo), (symbol, _ProcessInfoV1)):
                query = bind(names, device_type, ct.POINTER(ct.c_uint), ct.POINTER(info_type))
                if query is not None:
                    self._process_queries.append((query, info_type))
                    break

        self._devices = []
        for index in range(n_devices.value):
            device = device_type()
            if handle(index, ct.byref(device)) != 0:
                self._devices.append((index, None, None))
                continue
            label = ct.create_string_buffer(96)
            device_name = (
                label.value.decode(errors="replace") if (name and name(device, label, len(label)) == 0) else None
            )
            self._devices.append((index, device, device_name))
            # The driver initializes utilization and power telemetry on first use.
            self._query(self._util, device, _Utilization())
            self._query(self._power, device, ct.c_uint())

    @staticmethod
    def _query(function, device, result, *args):
        if function and function(device, *args, ct.byref(result)) == 0:
            return result
        return None

    def _process_memory(self, device):
        by_pid = {}
        for query, info_type in self._process_queries:
            # Start with space for the usual case and retry if the list grew.
            count = ct.c_uint(32)
            for _ in range(3):
                rows = (info_type * count.value)()
                status = query(device, ct.byref(count), rows)
                if status == 0:
                    for row in rows[: count.value]:
                        used = row.used_gpu_memory
                        if used != self._UNKNOWN_MEMORY:
                            # Compute and graphics may describe the same allocation.
                            by_pid[row.pid] = max(used, by_pid.get(row.pid, 0))
                    break
                if status != self._INSUFFICIENT_SIZE:
                    break
        return by_pid

    def read(self):
        gpus = []
        memory_by_gpu = {}
        for index, device, name in self._devices:
            if device is None:
                gpus.append(_gpu(index, name, None, None, None, None, None, None))
                continue
            util = self._query(self._util, device, _Utilization())
            memory = self._query(self._memory, device, _Memory())
            temp = self._query(self._temp, device, ct.c_uint(), 0)
            power = self._query(self._power, device, ct.c_uint())
            fan = self._query(self._fan, device, ct.c_uint())
            gpus.append(
                _gpu(
                    index,
                    name,
                    util.gpu if util is not None else None,
                    memory.used / _MIB if memory is not None else None,
                    memory.total / _MIB if memory is not None else None,
                    temp.value if temp is not None else None,
                    power.value / 1000 if power is not None else None,
                    fan.value if fan is not None else None,
                )
            )
            memory_by_gpu[index] = self._process_memory(device)
        return gpus, memory_by_gpu


class _NvidiaSMI:
    def __init__(self):
        self._command = shutil.which("nvidia-smi")

    def read(self):
        if self._command is None:
            return [], {}
        try:
            result = subprocess.run(
                [
                    self._command,
                    "--query-gpu=index,name,utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw,fan.speed",
                    "--format=csv,noheader,nounits",
                ],
                capture_output=True,
                text=True,
                errors="replace",
                timeout=1,
            )
        except (OSError, subprocess.TimeoutExpired):
            return [], {}
        if result.returncode:
            if "No devices were found" in result.stdout + result.stderr:
                self._command = None
            return [], {}
        gpus = []
        for row in csv.reader(result.stdout.splitlines(), skipinitialspace=True):
            if len(row) != 8:
                continue
            index, name, *values = row
            if index.isdecimal():
                gpus.append(_gpu(int(index), name.strip() or None, *map(_number, values)))
        return gpus, {}


class _LinuxReader:
    def __init__(self, proc_interval):
        self._proc_interval = proc_interval
        self._proc_time = None
        self._proc_ticks = {}
        self._proc_names = {}
        self._top_cpu = []
        self._top_mem = []
        self.vram_leaders = {}
        self._tick_rate = os.sysconf("SC_CLK_TCK")
        self._page_mib = os.sysconf("SC_PAGE_SIZE") / _MIB
        self._cpu_ticks = _cpu_ticks()
        self._frequencies = _frequency_paths()
        self._temperatures = _temperature_paths()
        try:
            self._gpu_reader = _NVML()
        except OSError:
            self._gpu_reader = _NvidiaSMI()

    def __call__(self):
        now = time.monotonic()
        current = _cpu_ticks()
        usage = {key: _cpu_usage(ticks, self._cpu_ticks.get(key)) for key, ticks in current.items()}
        self._cpu_ticks = current
        if self._proc_time is None or now - self._proc_time >= self._proc_interval:
            self._scan_processes(now)

        temps = {"cpu": None}
        for key, path in self._temperatures.items():
            value = _number(_read(path, 64))
            temps[key] = _rounded(value / 1000) if value is not None else None

        gpus, gpu_memory = self._gpu_reader.read()
        for gpu in gpus:
            temps[f"gpu{gpu['index']}"] = gpu["temp_c"]

        return {
            "ts": time.time(),
            "cpu": {
                "pct": usage.pop(b"cpu", None),
                "core_max_pct": max((pct for pct in usage.values() if pct is not None), default=None),
                "cores": len(usage) or os.cpu_count(),
                "load1": _number(_read("/proc/loadavg").split(b" ", 1)[0]),
                "freq_mhz": _cpu_frequency(self._frequencies),
                "temp_c": temps.get("cpu"),
            },
            "mem": _memory(),
            "gpus": gpus,
            "temps": temps,
            "top_cpu": self._top_cpu,
            "top_mem": self._top_mem,
            "top_vram": self._vram_processes(gpu_memory),
        }

    def _scan_processes(self, now):
        stats = {}
        names = {}
        rows = []
        boot_ticks = time.clock_gettime(time.CLOCK_BOOTTIME) * self._tick_rate
        elapsed_ticks = (now - self._proc_time) * self._tick_rate if self._proc_time is not None else 0
        try:
            with os.scandir("/proc") as entries:
                for entry in entries:
                    if not entry.name.isdecimal():
                        continue
                    stat = _process_stat(f"{entry.path}/stat")
                    if stat is None:
                        continue
                    comm, ticks, started, rss = stat
                    pid = int(entry.name)
                    previous = self._proc_ticks.get(pid)
                    if previous is not None and previous[0] == started and elapsed_ticks > 0:
                        cpu = 100 * max(0, ticks - previous[1]) / elapsed_ticks
                    else:
                        lifetime = boot_ticks - started
                        cpu = 100 * ticks / lifetime if lifetime >= 1 else None
                    stats[pid] = started, ticks
                    cached = self._proc_names.get(pid)
                    if cached is not None and cached[:2] == (started, comm):
                        name = cached[2]
                    else:
                        name = _process_name(pid, comm)
                    names[pid] = started, comm, name
                    rows.append(
                        {"pid": pid, "name": name, "cpu_pct": _rounded(cpu), "rss_mb": round(rss * self._page_mib, 1)}
                    )
        except OSError:
            pass

        self._proc_time = now
        self._proc_ticks = stats
        self._proc_names = names
        self._top_cpu = sorted(
            (row for row in rows if row["cpu_pct"] is not None), key=lambda row: row["cpu_pct"], reverse=True
        )
        self._top_mem = sorted(rows, key=lambda row: row["rss_mb"], reverse=True)

    def _vram_processes(self, gpu_memory):
        totals = {}
        self.vram_leaders = {}
        rows = {}

        def row(pid, used):
            if pid not in rows:
                name = self._proc_names.get(pid)
                if name is not None:
                    rows[pid] = name[2]
                else:
                    comm = _read(f"/proc/{pid}/comm", 256).strip()
                    rows[pid] = _process_name(pid, comm)
            return {"pid": pid, "name": rows[pid], "vram_mb": round(used / _MIB, 1)}

        for index, processes in gpu_memory.items():
            if processes:
                leader = max(processes, key=processes.get)
                self.vram_leaders[index] = row(leader, processes[leader])
                for pid, used in processes.items():
                    totals[pid] = totals.get(pid, 0) + used
        return [row(pid, totals[pid]) for pid in sorted(totals, key=totals.get, reverse=True)]


def _levels(value):
    if value is None:
        return ()
    return (value,) if isinstance(value, (int, float)) else tuple(value)


def _metric_rules(snap, thresholds):
    values = {}
    rules = {}

    def add(key, value, unit, delta=None, crossing=None, hysteresis=0, leader=None):
        values[key] = value
        # A leader is a process-list key or the index of the affected GPU.
        rules[key] = (unit, thresholds.get(delta), thresholds.get(crossing, ()), hysteresis, leader)

    cpu, mem = snap["cpu"], snap["mem"]
    add("cpu_pct", cpu.get("pct"), "%", "cpu_delta_pct", "cpu_pct", leader="top_cpu")
    add("cpu_temp_c", cpu.get("temp_c"), "°C", "temp_delta_c", "temp_c")
    add("mem_used_mb", mem.get("used_mb"), "MB", "ram_delta_mb", leader="top_mem")
    add(
        "mem_pct",
        mem.get("pct"),
        "%",
        crossing="ram_pct",
        hysteresis=thresholds["ram_hysteresis_pct"],
        leader="top_mem",
    )
    add("swap_used_mb", mem.get("swap_used_mb"), "MB", "swap_delta_mb")

    for gpu in snap["gpus"]:
        index = gpu["index"]
        prefix = f"gpu{index}"
        add(f"{prefix}_util_pct", gpu.get("util_pct"), "%", "gpu_util_delta_pct")
        add(f"{prefix}_vram_used_mb", gpu.get("vram_used_mb"), "MB", "vram_delta_mb", leader=index)
        add(f"{prefix}_vram_pct", gpu.get("vram_pct"), "%", crossing="vram_pct", leader=index)
        add(f"{prefix}_temp_c", gpu.get("temp_c"), "°C", "temp_delta_c", "temp_c")

    for key, value in snap["temps"].items():
        if _NVME_SENSOR.fullmatch(key):
            add(f"{key}_temp_c", value, "°C", crossing="nvme_temp_c")
    return values, rules


def _crossings(current, previous, sides, rules):
    crossings = []
    next_sides = {}
    for metric, value in current.items():
        if value is None:
            continue
        _, _, levels, margin, _ = rules[metric]
        for level in levels:
            key = metric, level
            was_above = sides.get(key)
            if was_above and margin:
                above = value > level - margin
            else:
                above = value >= level
            next_sides[key] = above
            if was_above is not None and above != was_above:
                kind = "crossed_up" if above else "crossed_down"
                crossings.append((metric, previous[metric], value, kind, level))
    return crossings, next_sides


def _deltas(current, previous, rules, active=None):
    deltas = []
    directions = {}
    for metric, value in current.items():
        old = previous.get(metric)
        threshold = rules[metric][1]
        if value is None or old is None or threshold is None:
            continue
        difference = value - old
        if difference and abs(difference) >= threshold:
            direction = 1 if difference > 0 else -1
            directions[metric] = direction
            if active is None or active.get(metric) != direction:
                deltas.append((metric, old, value, "delta", None))
    return deltas, directions


def _items(crossings, deltas, rules, snap, vram_leaders):
    result = []
    crossed_metrics = {change[0] for change in crossings}
    for metric, old, new, kind, level in crossings + deltas:
        if kind == "delta" and metric in crossed_metrics:
            continue
        unit, _, _, _, leader = rules[metric]
        details = []
        if level is not None:
            threshold = _value(level, unit, 1)
            details.append(f"{'above' if kind == 'crossed_up' else 'below'} {threshold}")
        if isinstance(leader, int):
            process = vram_leaders.get(leader)
            if process is None and len(snap["gpus"]) == 1 and snap["top_vram"]:
                process = snap["top_vram"][0]
            label = "vram"
        elif leader:
            process = next(iter(snap[leader]), None)
            label = "cpu" if leader == "top_cpu" else "ram"
        else:
            process = None
        if process is not None:
            details.append(f"top: {_format_process(process, label)}")
        result.append(
            {
                "metric": metric,
                "from": _rounded(old),
                "to": _rounded(new),
                "unit": unit,
                "kind": kind,
                "detail": ", ".join(details),
            }
        )
    return result


class PerfSampler:
    """Sample system performance and track changes independently for each client.

    A test reader can supply raw snapshot dictionaries. The optional clock is a
    monotonic seconds counter used for time windows and baseline age. Threshold
    overrides use the keys in DEFAULT_THRESHOLDS. Use None to disable a delta or crossing.
    """

    def __init__(
        self,
        interval: float = 2.0,
        history_seconds: int = 1800,
        proc_interval: float = 4.0,
        thresholds: dict | None = None,
        *,
        reader=None,
        clock=None,
    ):
        if interval <= 0 or history_seconds < 0 or proc_interval < 0:
            raise ValueError("interval must be positive and retention and process interval nonnegative")
        self._interval = float(interval)
        self._history_seconds = history_seconds
        self._thresholds = {**DEFAULT_THRESHOLDS, **(thresholds or {})}
        for key in ("ram_pct", "vram_pct", "cpu_pct", "temp_c", "nvme_temp_c"):
            self._thresholds[key] = _levels(self._thresholds[key])
        self._reader = _LinuxReader(proc_interval) if reader is None else reader
        self._clock = time.monotonic if clock is None else clock

        self._lock = threading.RLock()
        self._thread_lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self._latest = None
        self._smooth_window = deque()
        self._history = deque()
        self._baselines = OrderedDict()
        self._event_window = deque()
        self._event_values = {}
        self._event_sides = {}
        self._active_deltas = {}
        self._events = deque(maxlen=200)
        self._event_id = 0

    def start(self) -> None:
        with self._thread_lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, name="pcctl-perf", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        with self._thread_lock:
            self._stop.set()
            if self._thread is not None and self._thread is not threading.current_thread():
                self._thread.join()
                self._thread = None

    def _run(self):
        while not self._stop.is_set():
            start = time.monotonic()
            with self._lock:
                if self._stop.is_set():
                    return
                self._sample()
            self._stop.wait(max(0, self._interval - (time.monotonic() - start)))

    def _sample(self):
        now = self._clock()
        raw = self._reader()
        snap = {**raw, "cpu": dict(raw["cpu"]), "gpus": [dict(gpu) for gpu in raw["gpus"]]}
        values, self._rules = _metric_rules(snap, self._thresholds)
        self._smooth_window.append((now, values))
        while self._smooth_window[0][0] <= now - _SMOOTH_SECONDS:
            self._smooth_window.popleft()

        smoothed = {}
        for metric, value in values.items():
            if value is None:
                smoothed[metric] = None
                continue
            readings = [sample[metric] for _, sample in self._smooth_window if sample.get(metric) is not None]
            smoothed[metric] = sum(readings) / len(readings)

        snap["cpu"]["pct_avg"] = _rounded(smoothed["cpu_pct"])
        for gpu in snap["gpus"]:
            gpu["util_avg"] = _rounded(smoothed[f"gpu{gpu['index']}_util_pct"])
        self._latest = snap
        self._current = smoothed
        self._vram_leaders = getattr(self._reader, "vram_leaders", {})
        self._record_history(now, snap)
        self._record_events(now, smoothed, snap)

    def _record_history(self, now, snap):
        gpu = next((gpu for gpu in snap["gpus"] if gpu["index"] == 0), {})
        row = (
            snap["ts"],
            snap["cpu"].get("pct"),
            snap["mem"].get("used_mb"),
            gpu.get("util_pct"),
            gpu.get("vram_used_mb"),
            snap["cpu"].get("temp_c"),
            gpu.get("temp_c"),
        )
        self._history.append((now, row))
        while self._history[0][0] < now - self._history_seconds:
            self._history.popleft()

    def _record_events(self, now, smoothed, snap):
        crossings, sides = _crossings(smoothed, self._event_values, self._event_sides, self._rules)
        self._event_sides.update(sides)
        self._event_values.update((key, value) for key, value in smoothed.items() if value is not None)

        self._event_window.append((now, smoothed))
        cutoff = now - _EVENT_DELTA_SECONDS
        while len(self._event_window) > 1 and self._event_window[1][0] <= cutoff:
            self._event_window.popleft()
        old_time, previous = self._event_window[0]
        deltas = []
        if old_time <= cutoff:
            deltas, self._active_deltas = _deltas(
                smoothed,
                previous,
                self._rules,
                self._active_deltas,
            )
        items = _items(crossings, deltas, self._rules, snap, self._vram_leaders)
        if items:
            self._event_id += 1
            self._events.append(
                {"id": self._event_id, "ts": snap["ts"], "text": " | ".join(map(_format_item, items)), "items": items}
            )

    def _snapshot(self, top):
        if self._latest is None:
            self._sample()
        snap = dict(self._latest)
        for key in _TOP_KEYS:
            snap[key] = snap[key][: max(0, top)]
        return deepcopy(snap)

    def sample_now(self) -> dict:
        with self._lock:
            self._sample()
            return self._snapshot(5)

    def snapshot(self, top: int = 5) -> dict:
        with self._lock:
            return self._snapshot(top)

    def history(self, seconds: int = 300, points: int = 60) -> dict:
        with self._lock:
            rows = []
            if self._history and points > 0:
                cutoff = self._history[-1][0] - max(0, seconds)
                rows = [(now, row) for now, row in self._history if now >= cutoff]
                if len(rows) > points:
                    if points == 1:
                        rows = rows[-1:]
                    else:
                        last = len(rows) - 1
                        rows = [rows[round(i * last / (points - 1))] for i in range(points)]

            interval = self._interval
            if len(rows) > 1:
                interval = (rows[-1][0] - rows[0][0]) / (len(rows) - 1)
            result = {"interval_s": float(interval), **{key: [] for key in _HISTORY_KEYS}}
            for _, row in rows:
                for key, value in zip(_HISTORY_KEYS, row):
                    result[key].append(value)
            return result

    def _set_baseline(self, client, now, values, sides):
        self._baselines[client] = now, values, sides
        self._baselines.move_to_end(client)
        if len(self._baselines) > 200:
            self._baselines.popitem(last=False)

    def changes(self, client: str, peek: bool = False, force: bool = False) -> dict | None:
        with self._lock:
            if self._latest is None:
                self._sample()
            now = self._clock()
            baseline = self._baselines.get(client)
            if baseline is None:
                _, sides = _crossings(self._current, {}, {}, self._rules)
                self._set_baseline(client, now, self._current, sides)
                if force:
                    return {"since_s": 0.0, "items": [], "snapshot": self._snapshot(3)}
                return None

            self._baselines.move_to_end(client)
            then, previous, sides = baseline
            crossings, next_sides = _crossings(self._current, previous, sides, self._rules)
            deltas, _ = _deltas(self._current, previous, self._rules)
            if not crossings and not deltas and not force:
                if not peek:
                    # A sensor that appears after baseline creation needs a first reading.
                    new = {
                        key: value
                        for key, value in self._current.items()
                        if value is not None and previous.get(key) is None
                    }
                    if new:
                        new_sides = {key: value for key, value in next_sides.items() if key[0] in new}
                        self._set_baseline(client, then, {**previous, **new}, {**sides, **new_sides})
                return None

            items = _items(crossings, deltas, self._rules, self._latest, self._vram_leaders)
            if not peek:
                values = {**previous, **{key: value for key, value in self._current.items() if value is not None}}
                self._set_baseline(client, now, values, {**sides, **next_sides})
            return {"since_s": round(now - then, 1), "items": items, "snapshot": self._snapshot(3)}

    def events(self, since_id: int = 0, limit: int = 50) -> list[dict]:
        with self._lock:
            return deepcopy([event for event in self._events if event["id"] > since_id][: max(0, limit)])


def _value(value, unit="", digits=0):
    if value is None:
        return "—"
    number = f"{value:.{digits}f}"
    if digits:
        number = number.rstrip("0").rstrip(".")
    separator = " " if unit in {"MB", "GB", "W"} else ""
    return f"{number}{separator}{unit}"


def _size(mib):
    return _value(mib / 1024, "GB", 1) if mib is not None and mib >= 1024 else _value(mib, "MB")


def _usage(used, total, pct):
    used, total = (_value(mib / 1024, digits=1) if mib is not None else "—" for mib in (used, total))
    return f"{used}/{total} GB ({_value(pct, '%')})"


def _format_process(process, label):
    if label == "cpu":
        usage = _value(process.get("cpu_pct"), "%")
    else:
        usage = _size(process.get("rss_mb" if label == "ram" else "vram_mb"))
    return f"{process['name']} {usage}"


def format_snapshot(snap: dict, top: int = 3) -> str:
    cpu, mem = snap["cpu"], snap["mem"]
    extras = [f"avg {_value(cpu.get('pct_avg'), '%')}", f"max core {_value(cpu.get('core_max_pct'), '%')}"]
    if cpu.get("temp_c") is not None:
        extras.append(_value(cpu["temp_c"], "°C"))
    swap = mem.get("swap_used_mb")
    lines = [
        f"CPU {_value(cpu.get('pct'), '%')} ({', '.join(extras)})"
        f" | RAM {_usage(mem.get('used_mb'), mem.get('total_mb'), mem.get('pct'))}"
        f" | swap {_size(swap) if swap != 0 else '0'} | load {_value(cpu.get('load1'), digits=2)}"
    ]
    gpus = snap["gpus"]
    for gpu in gpus[:4]:
        name = (gpu.get("name") or str(gpu["index"])).removeprefix("NVIDIA ").removeprefix("GeForce ")
        fields = [
            f"GPU {name} {_value(gpu.get('util_pct'), '%')}",
            f"VRAM {_usage(gpu.get('vram_used_mb'), gpu.get('vram_total_mb'), gpu.get('vram_pct'))}",
        ]
        for key, unit, prefix in (("temp_c", "°C", ""), ("power_w", "W", ""), ("fan_pct", "%", "fan ")):
            if gpu.get(key) is not None:
                fields.append(prefix + _value(gpu[key], unit))
        lines.append(" | ".join(fields))
    if len(gpus) > 4:
        lines[-1] += f" | +{len(gpus) - 4} GPUs"

    groups = []
    for label, key in zip(("cpu", "ram", "vram"), _TOP_KEYS):
        processes = snap[key][: max(0, top)]
        if processes:
            groups.append(f"top {label}: " + ", ".join(_format_process(proc, label) for proc in processes))
    if groups:
        lines.append(" | ".join(groups))
    return "\n".join(lines)


_METRIC_LABELS = {
    "cpu_pct": "CPU",
    "cpu_temp_c": "CPU temp",
    "mem_used_mb": "RAM",
    "mem_pct": "RAM",
    "swap_used_mb": "swap",
    "util_pct": "util",
    "vram_used_mb": "VRAM",
    "vram_pct": "VRAM",
    "temp_c": "temp",
}


def _format_item(item):
    metric = item["metric"]
    if metric.startswith("gpu"):
        gpu, _, field = metric.partition("_")
        label = f"GPU {gpu[3:]} {_METRIC_LABELS.get(field, field)}"
    else:
        label = _METRIC_LABELS.get(metric, metric.removesuffix("_temp_c").replace("_", " ") + " temp")
    unit = item["unit"]
    display = _size if unit == "MB" else lambda value: _value(value, unit, 1)
    text = f"{label} {display(item['from'])} → {display(item['to'])}"
    return text + (f" ({item['detail']})" if item["detail"] else "")


def format_changes(ch: dict) -> str:
    items = ch["items"]
    if not items:
        return "PERF CHANGE: " + format_snapshot(ch["snapshot"], top=0).splitlines()[0]
    lines = [_format_item(item) for item in items[:4]]
    if len(items) > 4:
        lines[-1] += f" | +{len(items) - 4} more"
    return "PERF CHANGE: " + "\n".join(lines)


def _main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--watch", action="store_true", help="sample every two seconds")
    parser.add_argument("--json", action="store_true", help="print each snapshot as JSON")
    args = parser.parse_args()
    sampler = PerfSampler()
    try:
        while True:
            snap = sampler.sample_now()
            print(json.dumps(snap) if args.json else format_snapshot(snap), flush=True)
            if not args.watch:
                break
            time.sleep(2)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    _main()
