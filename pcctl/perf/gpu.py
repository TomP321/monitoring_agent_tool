"""NVIDIA telemetry via the native library or command fallback."""

import csv
import ctypes as ct
import shutil
import subprocess
import weakref
from dataclasses import dataclass
from typing import Any

from .common import MIB, Wire, number, percentage, rounded


class Utilization(ct.Structure):
    """Native NVML structure."""

    gpu: int
    memory: int
    _fields_ = [("gpu", ct.c_uint), ("memory", ct.c_uint)]


class Memory(ct.Structure):
    """Native NVML structure."""

    total: int
    free: int
    used: int
    _fields_ = [(key, ct.c_ulonglong) for key in ("total", "free", "used")]


class ProcessInfoV1(ct.Structure):
    """Native NVML structure."""

    pid: int
    used_gpu_memory: int
    _fields_ = [("pid", ct.c_uint), ("used_gpu_memory", ct.c_ulonglong)]


class ProcessInfo(ct.Structure):
    """Native NVML structure."""

    pid: int
    used_gpu_memory: int
    gpu_instance_id: int
    compute_instance_id: int
    _fields_ = [*ProcessInfoV1._fields_, ("gpu_instance_id", ct.c_uint), ("compute_instance_id", ct.c_uint)]


def gpu(
    index: int,
    name: str | None,
    util: float | None,
    used: float | None,
    total: float | None,
    temp: float | None,
    power: float | None,
    fan: float | None,
) -> Wire:
    """Build the GPU wire record."""
    return {
        "index": index,
        "name": name,
        "util_pct": rounded(util),
        "vram_used_mb": rounded(used),
        "vram_total_mb": rounded(total),
        "vram_pct": percentage(used, total),
        "temp_c": rounded(temp),
        "power_w": rounded(power),
        "fan_pct": rounded(fan),
    }


@dataclass(init=False)
class NVML:
    """Native GPU sensor handles and bound entry points."""

    util: Any
    memory: Any
    temp: Any
    power: Any
    fan: Any
    process_queries: list[tuple[Any, Any]]
    devices: list[tuple[int, ct.c_void_p | None, str | None]]

    INSUFFICIENT_SIZE = 7
    UNKNOWN_MEMORY = 2**64 - 1

    def __init__(self) -> None:
        library = ct.CDLL("libnvidia-ml.so.1")

        def bind(names: str, *argtypes: object) -> Any:  # noqa: ANN401 - dynamically bound ctypes function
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
        self.util = bind("DeviceGetUtilizationRates", device_type, ct.POINTER(Utilization))
        self.memory = bind("DeviceGetMemoryInfo", device_type, ct.POINTER(Memory))
        self.temp = bind("DeviceGetTemperature", device_type, ct.c_uint, ct.POINTER(ct.c_uint))
        self.power = bind("DeviceGetPowerUsage", device_type, ct.POINTER(ct.c_uint))
        self.fan = bind("DeviceGetFanSpeed", device_type, ct.POINTER(ct.c_uint))

        self.process_queries = []
        for kind in ("Compute", "Graphics"):
            symbol = f"DeviceGet{kind}RunningProcesses"
            for names, info_type in ((f"{symbol}_v3 {symbol}_v2", ProcessInfo), (symbol, ProcessInfoV1)):
                query = bind(names, device_type, ct.POINTER(ct.c_uint), ct.POINTER(info_type))
                if query is not None:
                    self.process_queries.append((query, info_type))
                    break

        self.devices = []
        for index in range(n_devices.value):
            device = device_type()
            if handle(index, ct.byref(device)) != 0:
                self.devices.append((index, None, None))
                continue
            label = ct.create_string_buffer(96)
            device_name = (
                label.value.decode(errors="replace") if (name and name(device, label, len(label)) == 0) else None
            )
            self.devices.append((index, device, device_name))
            # The driver initializes utilization and power telemetry on first use.
            query_value(self.util, device, Utilization())
            query_value(self.power, device, ct.c_uint())

    def read(self) -> tuple[list[Wire], dict[int, dict[int, int]]]:
        """Read native GPU counters."""
        return read_nvml(self)


def query_value(function: Any, device: ct.c_void_p, result: Any, *args: object) -> Any:  # noqa: ANN401 - ctypes boundary
    """Read one optional ctypes counter."""
    if function and function(device, *args, ct.byref(result)) == 0:
        return result
    return None


def process_memory(reader: NVML, device: ct.c_void_p) -> dict[int, int]:
    """Read process allocations, deduplicating compute and graphics."""
    by_pid: dict[int, int] = {}
    for query, info_type in reader.process_queries:
        # Start with space for the usual case and retry if the list grew.
        count = ct.c_uint(32)
        for unused_attempt in range(3):
            rows = (info_type * count.value)()
            status = query(device, ct.byref(count), rows)
            if status == 0:
                for row in rows[: count.value]:
                    used = row.used_gpu_memory
                    if used != reader.UNKNOWN_MEMORY:
                        # Compute and graphics may describe the same allocation.
                        by_pid[row.pid] = max(used, by_pid.get(row.pid, 0))
                break
            if status != reader.INSUFFICIENT_SIZE:
                break
    return by_pid


def read_nvml(reader: NVML) -> tuple[list[Wire], dict[int, dict[int, int]]]:
    """Read each enumerated native GPU."""
    gpus: list[Wire] = []
    memory_by_gpu: dict[int, dict[int, int]] = {}
    for index, device, name in reader.devices:
        if device is None:
            gpus.append(gpu(index, name, None, None, None, None, None, None))
            continue
        util = query_value(reader.util, device, Utilization())
        memory = query_value(reader.memory, device, Memory())
        temp = query_value(reader.temp, device, ct.c_uint(), 0)
        power = query_value(reader.power, device, ct.c_uint())
        fan = query_value(reader.fan, device, ct.c_uint())
        gpus.append(
            gpu(
                index,
                name,
                util.gpu if util is not None else None,
                memory.used / MIB if memory is not None else None,
                memory.total / MIB if memory is not None else None,
                temp.value if temp is not None else None,
                power.value / 1000 if power is not None else None,
                fan.value if fan is not None else None,
            )
        )
        memory_by_gpu[index] = process_memory(reader, device)
    return gpus, memory_by_gpu


@dataclass(init=False)
class NvidiaSMI:
    """Fallback command path."""

    command: str | None

    def __init__(self) -> None:
        self.command = shutil.which("nvidia-smi")

    def read(self) -> tuple[list[Wire], dict[int, dict[int, int]]]:
        """Read GPU counters via the fallback command."""
        return read_smi(self)


def read_smi(reader: NvidiaSMI) -> tuple[list[Wire], dict[int, dict[int, int]]]:
    """Query and parse the fallback CSV."""
    if reader.command is None:
        return [], {}
    try:
        result = subprocess.run(
            [
                reader.command,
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
            reader.command = None
        return [], {}
    gpus: list[Wire] = []
    for row in csv.reader(result.stdout.splitlines(), skipinitialspace=True):
        if len(row) != 8:
            continue
        index, name, *values = row
        if index.isdecimal():
            gpus.append(gpu(int(index), name.strip() or None, *map(number, values)))
    return gpus, {}
