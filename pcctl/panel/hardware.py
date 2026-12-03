"""Pure hardware meter rendering."""

from dataclasses import dataclass

from .common import Wire, number


@dataclass(frozen=True)
class Meter:
    """Rendered hardware meter."""

    label: str
    text: str
    fraction: float
    warning: bool


def hardware_meters(snapshot: Wire) -> list[Meter]:
    """Render available CPU, memory and GPU measurements."""
    meters: list[Meter] = []

    def add(label: str, value: object, unit: str, text: str | None = None) -> None:
        reading = number(value)
        if reading is not None:
            meters.append(
                Meter(
                    label,
                    text or f"{reading:.0f}{unit}",
                    min(1, max(0, reading / 100)),
                    reading > (80 if unit == " °C" else 85),
                )
            )

    def memory(label: str, source: Wire, prefix: str = "") -> None:
        used = number(source.get(prefix + "used_mb"))
        total = number(source.get(prefix + "total_mb"))
        pct = number(source.get(prefix + "pct"))
        if used is not None and total is not None and total > 0:
            text = f"{used / 1024:.1f}/{total / 1024:.1f} GB"
            add(label, pct if pct is not None else 100 * used / total, "%", text)
        else:
            add(label, pct, "%")

    cpu = snapshot.get("cpu") or {}
    add("CPU", cpu.get("pct"), "%")
    add("Temp. CPU", cpu.get("temp_c"), " °C")
    memory("RAM", snapshot.get("mem") or {})
    gpus = snapshot.get("gpus") or []
    for i, gpu in enumerate(gpus):
        suffix = f" {gpu.get('index', i)}" if len(gpus) > 1 else ""
        add("GPU" + suffix, gpu.get("util_pct"), "%")
        memory("VRAM" + suffix, gpu, "vram_")
        add("Temp. GPU" + suffix, gpu.get("temp_c"), " °C")
    return meters
