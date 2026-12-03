"""Human-readable telemetry and change notes."""

from types import MappingProxyType

from .common import TOP_KEYS, Wire


def value(value: float | None, unit: str = "", digits: int = 0) -> str:
    """Format a reading with units."""
    if value is None:
        return "—"
    number = f"{value:.{digits}f}"
    if digits:
        number = number.rstrip("0").rstrip(".")
    separator = " " if unit in {"MB", "GB", "W"} else ""
    return f"{number}{separator}{unit}"


def size(mib: float | None) -> str:
    """Render MiB as MB or GB."""
    return value(mib / 1024, "GB", 1) if mib is not None and mib >= 1024 else value(mib, "MB")


def usage(used: float | None, total: float | None, pct: float | None) -> str:
    """Render capacity and utilization."""
    used_text, total_text = (value(mib / 1024, digits=1) if mib is not None else "—" for mib in (used, total))
    return f"{used_text}/{total_text} GB ({value(pct, '%')})"


def format_process(process: Wire, label: str) -> str:
    """Render one process and its resource usage."""
    if label == "cpu":
        usage = value(process.get("cpu_pct"), "%")
    else:
        usage = size(process.get("rss_mb" if label == "ram" else "vram_mb"))
    return f"{process['name']} {usage}"


def format_snapshot(snap: Wire, top: int = 3) -> str:
    """Render one telemetry snapshot."""
    cpu, mem = snap["cpu"], snap["mem"]
    extras = [f"avg {value(cpu.get('pct_avg'), '%')}", f"max core {value(cpu.get('core_max_pct'), '%')}"]
    if cpu.get("temp_c") is not None:
        extras.append(value(cpu["temp_c"], "°C"))
    swap = mem.get("swap_used_mb")
    lines = [
        f"CPU {value(cpu.get('pct'), '%')} ({', '.join(extras)})"
        f" | RAM {usage(mem.get('used_mb'), mem.get('total_mb'), mem.get('pct'))}"
        f" | swap {size(swap) if swap != 0 else '0'} | load {value(cpu.get('load1'), digits=2)}"
    ]
    gpus = snap["gpus"]
    for gpu in gpus[:4]:
        name = (gpu.get("name") or str(gpu["index"])).removeprefix("NVIDIA ").removeprefix("GeForce ")
        fields = [
            f"GPU {name} {value(gpu.get('util_pct'), '%')}",
            f"VRAM {usage(gpu.get('vram_used_mb'), gpu.get('vram_total_mb'), gpu.get('vram_pct'))}",
        ]
        for key, unit, prefix in (("temp_c", "°C", ""), ("power_w", "W", ""), ("fan_pct", "%", "fan ")):
            if gpu.get(key) is not None:
                fields.append(prefix + value(gpu[key], unit))
        lines.append(" | ".join(fields))
    if len(gpus) > 4:
        lines[-1] += f" | +{len(gpus) - 4} GPUs"

    groups = []
    for label, key in zip(("cpu", "ram", "vram"), TOP_KEYS, strict=False):
        processes = snap[key][: max(0, top)]
        if processes:
            groups.append(f"top {label}: " + ", ".join(format_process(proc, label) for proc in processes))
    if groups:
        lines.append(" | ".join(groups))
    return "\n".join(lines)


METRIC_LABELS = MappingProxyType(
    {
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
)


def format_item(item: Wire) -> str:
    """Render one substantial change."""
    metric = item["metric"]
    if metric.startswith("gpu"):
        gpu, unused_separator, field = metric.partition("_")
        label = f"GPU {gpu[3:]} {METRIC_LABELS.get(field, field)}"
    else:
        label = METRIC_LABELS.get(metric, metric.removesuffix("_temp_c").replace("_", " ") + " temp")
    unit = item["unit"]
    display = size if unit == "MB" else lambda reading: value(reading, unit, 1)
    text = f"{label} {display(item['from'])} → {display(item['to'])}"
    return text + (f" ({item['detail']})" if item["detail"] else "")


def format_changes(ch: Wire) -> str:
    """Render the bounded client change note."""
    items = ch["items"]
    if not items:
        return "PERF CHANGE: " + format_snapshot(ch["snapshot"], top=0).splitlines()[0]
    lines = [format_item(item) for item in items[:4]]
    if len(items) > 4:
        lines[-1] += f" | +{len(items) - 4} more"
    return "PERF CHANGE: " + "\n".join(lines)
