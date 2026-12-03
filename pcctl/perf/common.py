"""Shared numeric conversions and telemetry wire values."""

import math
from types import MappingProxyType
from typing import Any, SupportsFloat, cast

type Wire = dict[str, Any]
type Metrics = dict[str, float | None]
type Sides = dict[tuple[str, float], bool]
type Rule = tuple[str, float | None, tuple[float, ...], float, str | int | None]
type Rules = dict[str, Rule]
type Change = tuple[str, float | None, float, str, float | None]


DEFAULT_THRESHOLDS = MappingProxyType(
    {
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
)

MIB = 1024**2
SMOOTH_SECONDS = 10
EVENT_DELTA_SECONDS = 60
TOP_KEYS = ("top_cpu", "top_mem", "top_vram")
HISTORY_KEYS = (
    "ts",
    "cpu_pct",
    "mem_used_mb",
    "gpu_util_pct",
    "vram_used_mb",
    "cpu_temp_c",
    "gpu_temp_c",
)


def number(value: object) -> float | None:
    """Convert a sensor value to a finite number."""
    try:
        number = float(cast(SupportsFloat | str | bytes, value))
        return number if math.isfinite(number) else None
    except (ValueError, TypeError):
        return None


def rounded(value: float | None, digits: int = 1) -> float | None:
    """Round an available reading."""
    return None if value is None else round(value, digits)


def difference(total: float | None, available: float | None) -> float | None:
    """Compute nonnegative used capacity."""
    return None if total is None or available is None else max(0, total - available)


def percentage(amount: float | None, total: float | None) -> float | None:
    """Compute a percentage when the total is known."""
    return rounded(100 * amount / total) if amount is not None and total else None
