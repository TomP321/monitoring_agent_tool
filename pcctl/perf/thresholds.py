"""Threshold rules and substantial change detection."""

import re
from collections.abc import Iterable
from typing import cast

from .common import Change, Metrics, Rules, Sides, Wire, rounded
from .formatting import format_process
from .formatting import value as format_value

NVME_SENSOR = re.compile(r"nvme\d+(?:_.*)?")


def levels(value: object) -> tuple[float, ...]:
    """Normalize one or more threshold levels."""
    if value is None:
        return ()
    return (value,) if isinstance(value, (int, float)) else tuple(cast(Iterable[float], value))


def metric_rules(snap: Wire, thresholds: Wire) -> tuple[Metrics, Rules]:
    """Collect readings and their applicable threshold rules."""
    values: Metrics = {}
    rules: Rules = {}

    def add(
        key: str,
        value: float | None,
        unit: str,
        delta: str | None = None,
        crossing: str | None = None,
        hysteresis: float = 0,
        leader: str | int | None = None,
    ) -> None:
        values[key] = value
        # A leader is a process-list key or the index of the affected GPU.
        rules[key] = (
            unit,
            thresholds.get(delta) if delta is not None else None,
            thresholds.get(crossing, ()) if crossing is not None else (),
            hysteresis,
            leader,
        )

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

    for key, reading in snap["temps"].items():
        if NVME_SENSOR.fullmatch(key):
            add(f"{key}_temp_c", reading, "°C", crossing="nvme_temp_c")
    return values, rules


def crossings(current: Metrics, previous: Metrics, sides: Sides, rules: Rules) -> tuple[list[Change], Sides]:
    """Detect hysteresis-aware threshold crossings."""
    crossings: list[Change] = []
    next_sides = {}
    for metric, value in current.items():
        if value is None:
            continue
        unused_unit, unused_delta, thresholds, margin, unused_leader = rules[metric]
        for level in thresholds:
            key = metric, level
            was_above = sides.get(key)
            above = value > level - margin if was_above and margin else value >= level
            next_sides[key] = above
            if was_above is not None and above != was_above:
                kind = "crossed_up" if above else "crossed_down"
                crossings.append((metric, previous[metric], value, kind, level))
    return crossings, next_sides


def deltas(
    current: Metrics, previous: Metrics, rules: Rules, active: dict[str, int] | None = None
) -> tuple[list[Change], dict[str, int]]:
    """Detect large changes and track their directions."""
    deltas: list[Change] = []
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


def items(
    crossings: list[Change], deltas: list[Change], rules: Rules, snap: Wire, vram_leaders: dict[int, Wire]
) -> list[Wire]:
    """Build wire change records with process context."""
    result = []
    crossed_metrics = {change[0] for change in crossings}
    for metric, old, new, kind, level in crossings + deltas:
        if kind == "delta" and metric in crossed_metrics:
            continue
        unit, unused_delta, unused_levels, unused_margin, leader = rules[metric]
        details = []
        if level is not None:
            threshold = format_value(level, unit, 1)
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
            details.append(f"top: {format_process(process, label)}")
        result.append(
            {
                "metric": metric,
                "from": rounded(old),
                "to": rounded(new),
                "unit": unit,
                "kind": kind,
                "detail": ", ".join(details),
            }
        )
    return result
