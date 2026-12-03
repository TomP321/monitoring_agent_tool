"""Sampling, history, baselines and event retention."""

from __future__ import annotations

import sys
import threading
import time
from copy import deepcopy
from typing import TYPE_CHECKING

from .common import EVENT_DELTA_SECONDS, HISTORY_KEYS, SMOOTH_SECONDS, TOP_KEYS, Change, Metrics, Sides, Wire, rounded
from .formatting import format_item
from .thresholds import crossings, deltas, metric_rules
from .thresholds import items as change_items

if TYPE_CHECKING:
    from .sampler import PerfSampler


def start(sampler: PerfSampler) -> None:
    """Start the sampler thread if it is not running."""
    with sampler.thread_lock:
        if sampler.thread is not None and sampler.thread.is_alive():
            return
        sampler.stop_event.clear()
        sampler.thread = threading.Thread(target=run, args=(sampler,), name="pcctl-perf", daemon=True)
        sampler.thread.start()


def stop(sampler: PerfSampler) -> None:
    """Stop and join the sampler thread."""
    with sampler.thread_lock:
        sampler.stop_event.set()
        if sampler.thread is not None and sampler.thread is not threading.current_thread():
            sampler.thread.join()
            sampler.thread = None


def run(sampler: PerfSampler) -> None:
    """Sample at the configured interval until stopped."""
    while not sampler.stop_event.is_set():
        start = time.monotonic()
        with sampler.lock:
            if sampler.stop_event.is_set():
                return
            try:
                sample(sampler)
            except Exception as error:
                print(f"perf: sample: {error!r}", file=sys.stderr)
        sampler.stop_event.wait(max(0, sampler.interval - (time.monotonic() - start)))


def sample(sampler: PerfSampler) -> None:
    """Read sensors and update smoothing, history and events."""
    now = sampler.clock()
    raw = sampler.reader()
    snap = {**raw, "cpu": dict(raw["cpu"]), "gpus": [dict(gpu) for gpu in raw["gpus"]]}
    values, sampler.rules = metric_rules(snap, sampler.thresholds)
    sampler.smooth_window.append((now, values))
    while sampler.smooth_window[0][0] <= now - SMOOTH_SECONDS:
        sampler.smooth_window.popleft()

    smoothed: Metrics = {}
    for metric, value in values.items():
        if value is None:
            smoothed[metric] = None
            continue
        readings = [
            reading for unused_time, readings in sampler.smooth_window if (reading := readings.get(metric)) is not None
        ]
        smoothed[metric] = sum(readings) / len(readings)

    snap["cpu"]["pct_avg"] = rounded(smoothed["cpu_pct"])
    for gpu in snap["gpus"]:
        gpu["util_avg"] = rounded(smoothed[f"gpu{gpu['index']}_util_pct"])
    sampler.latest = snap
    sampler.current = smoothed
    sampler.vram_leaders = getattr(sampler.reader, "vram_leaders", {})
    record_history(sampler, now, snap)
    record_events(sampler, now, smoothed, snap)


def record_history(sampler: PerfSampler, now: float, snap: Wire) -> None:
    """Retain the latest readings in the history window."""
    gpu: Wire = next((gpu for gpu in snap["gpus"] if gpu["index"] == 0), {})
    row = (
        snap["ts"],
        snap["cpu"].get("pct"),
        snap["mem"].get("used_mb"),
        gpu.get("util_pct"),
        gpu.get("vram_used_mb"),
        snap["cpu"].get("temp_c"),
        gpu.get("temp_c"),
    )
    sampler.history_rows.append((now, row))
    while sampler.history_rows[0][0] < now - sampler.history_seconds:
        sampler.history_rows.popleft()


def record_events(sampler: PerfSampler, now: float, smoothed: Metrics, snap: Wire) -> None:
    """Record substantial crossings and delta events."""
    crossed, sides = crossings(smoothed, sampler.event_values, sampler.event_sides, sampler.rules)
    sampler.event_sides.update(sides)
    sampler.event_values.update((key, value) for key, value in smoothed.items() if value is not None)

    sampler.event_window.append((now, smoothed))
    cutoff = now - EVENT_DELTA_SECONDS
    while len(sampler.event_window) > 1 and sampler.event_window[1][0] <= cutoff:
        sampler.event_window.popleft()
    old_time, previous = sampler.event_window[0]
    delta_changes: list[Change] = []
    if old_time <= cutoff:
        delta_changes, sampler.active_deltas = deltas(
            smoothed,
            previous,
            sampler.rules,
            sampler.active_deltas,
        )
    changed_items = change_items(crossed, delta_changes, sampler.rules, snap, sampler.vram_leaders)
    if changed_items:
        sampler.event_id += 1
        sampler.event_rows.append(
            {
                "id": sampler.event_id,
                "ts": snap["ts"],
                "text": " | ".join(map(format_item, changed_items)),
                "items": changed_items,
            }
        )


def snapshot_unlocked(sampler: PerfSampler, top: int) -> Wire:
    """Copy a bounded snapshot while holding the sampling lock."""
    if sampler.latest is None:
        sample(sampler)
    assert sampler.latest is not None
    snap = dict(sampler.latest)
    for key in TOP_KEYS:
        snap[key] = snap[key][: max(0, top)]
    return deepcopy(snap)


def sample_now(sampler: PerfSampler) -> Wire:
    """Sample immediately and return a copied snapshot."""
    with sampler.lock:
        sample(sampler)
        return snapshot_unlocked(sampler, 5)


def snapshot(sampler: PerfSampler, top: int = 5) -> Wire:
    """Return a copied snapshot limited to the requested processes."""
    with sampler.lock:
        return snapshot_unlocked(sampler, top)


def history(sampler: PerfSampler, seconds: int = 300, points: int = 60) -> Wire:
    """Return history points within the requested interval."""
    with sampler.lock:
        rows = []
        if sampler.history_rows and points > 0:
            cutoff = sampler.history_rows[-1][0] - max(0, seconds)
            rows = [(now, row) for now, row in sampler.history_rows if now >= cutoff]
            if len(rows) > points:
                if points == 1:
                    rows = rows[-1:]
                else:
                    last = len(rows) - 1
                    rows = [rows[round(i * last / (points - 1))] for i in range(points)]

        interval = sampler.interval
        if len(rows) > 1:
            interval = (rows[-1][0] - rows[0][0]) / (len(rows) - 1)
        result: Wire = {"interval_s": float(interval), **{key: [] for key in HISTORY_KEYS}}
        for unused_value, row in rows:
            for key, value in zip(HISTORY_KEYS, row, strict=True):
                result[key].append(value)
        return result


def set_baseline(sampler: PerfSampler, client: str, now: float, values: Metrics, sides: Sides) -> None:
    """Update the client baseline and bounded LRU order."""
    sampler.baselines[client] = now, values, sides
    sampler.baselines.move_to_end(client)
    if len(sampler.baselines) > 200:
        sampler.baselines.popitem(last=False)


def changes(sampler: PerfSampler, client: str, *, peek: bool = False, force: bool = False) -> Wire | None:
    """Report substantial changes since the client baseline."""
    with sampler.lock:
        if sampler.latest is None:
            sample(sampler)
        now = sampler.clock()
        baseline = sampler.baselines.get(client)
        if baseline is None:
            unused_crossings, sides = crossings(sampler.current, {}, {}, sampler.rules)
            set_baseline(sampler, client, now, sampler.current, sides)
            if force:
                return {"since_s": 0.0, "items": [], "snapshot": snapshot_unlocked(sampler, 3)}
            return None

        sampler.baselines.move_to_end(client)
        then, previous, sides = baseline
        crossed, next_sides = crossings(sampler.current, previous, sides, sampler.rules)
        delta_changes, unused_directions = deltas(sampler.current, previous, sampler.rules)
        if not crossed and not delta_changes and not force:
            if not peek:
                # A sensor that appears after baseline creation needs a first reading.
                new = {
                    key: value
                    for key, value in sampler.current.items()
                    if value is not None and previous.get(key) is None
                }
                if new:
                    new_sides = {key: value for key, value in next_sides.items() if key[0] in new}
                    set_baseline(sampler, client, then, {**previous, **new}, {**sides, **new_sides})
            return None

        assert sampler.latest is not None
        changed_items = change_items(crossed, delta_changes, sampler.rules, sampler.latest, sampler.vram_leaders)
        if not peek:
            values = {**previous, **{key: value for key, value in sampler.current.items() if value is not None}}
            set_baseline(sampler, client, now, values, {**sides, **next_sides})
        return {"since_s": round(now - then, 1), "items": changed_items, "snapshot": snapshot_unlocked(sampler, 3)}


def events(sampler: PerfSampler, since_id: int = 0, limit: int = 50) -> list[Wire]:
    """Return the bounded event sequence after the requested ID."""
    with sampler.lock:
        return deepcopy([event for event in sampler.event_rows if event["id"] > since_id][: max(0, limit)])
