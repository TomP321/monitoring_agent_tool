# Spec: pcctl/perf.py  (performance sampler)

Part of `pcctl`, a local tool that gives AI coding agents (Claude Code, Codex) screen/input control and
system-performance awareness on this machine (Ubuntu 26.04, GNOME 50 Wayland, Ryzen 9 5900X, RTX 4070 SUPER,
Python 3.14). You own ONLY these files: `pcctl/perf.py`, `tests/test_perf.py`. Do not touch anything else.

Hard constraints
- Python standard library ONLY (no psutil, no pip). `ctypes` is allowed and expected for NVML
  (`libnvidia-ml.so.1`); fall back to parsing `nvidia-smi --query-gpu=... --format=csv,noheader,nounits`
  if NVML cannot be loaded; if there is no NVIDIA GPU at all, `gpus` is `[]` and nothing fails.
- Must be cheap: one sample must cost well under 10 ms of CPU on this machine (top-process scan included,
  /proc scan of all pids is fine but do it at most every `proc_interval` seconds, default 4 s).
- Thread-safe: `PerfSampler` runs its own daemon thread; all public methods may be called from other threads.
- Never raise from public methods because a sensor is missing; missing values are `None`.

Public API (exact names; the daemon imports these)

```python
class PerfSampler:
    def __init__(self, interval: float = 2.0, history_seconds: int = 1800, proc_interval: float = 4.0,
                 thresholds: dict | None = None): ...
    def start(self) -> None          # start background sampling thread (idempotent)
    def stop(self) -> None
    def sample_now(self) -> dict     # force one sample synchronously (used by tests / first call)
    def snapshot(self, top: int = 5) -> dict
    def history(self, seconds: int = 300, points: int = 60) -> dict
    def changes(self, client: str, peek: bool = False, force: bool = False) -> dict | None
    def events(self, since_id: int = 0, limit: int = 50) -> list[dict]

def format_snapshot(snap: dict, top: int = 3) -> str   # compact, <= ~6 short lines, plain text
def format_changes(ch: dict) -> str                    # 1-4 short lines, starts with "PERF CHANGE:"
DEFAULT_THRESHOLDS: dict
```

`snapshot()` returns (all numbers rounded sensibly, MB = MiB):
```
{"ts": float epoch,
 "cpu": {"pct": instantaneous total %, "pct_avg": mean over last ~10 s, "core_max_pct": busiest core %,
         "cores": int, "load1": float, "freq_mhz": mean current freq or None, "temp_c": k10temp Tctl or None},
 "mem": {"total_mb", "used_mb" (total - MemAvailable), "avail_mb", "pct", "swap_used_mb", "swap_total_mb"},
 "gpus": [{"index", "name", "util_pct", "util_avg" (~10 s mean), "vram_used_mb", "vram_total_mb", "vram_pct",
           "temp_c", "power_w", "fan_pct"}],
 "temps": {"cpu": c, "gpu0": c, "nvme0": c, "nvme1": c, ...}   # every hwmon temperature worth showing, short keys
 "top_cpu":  [{"pid", "name", "cpu_pct" (100 = one full core), "rss_mb"}],   # top N by cpu
 "top_mem":  [{"pid", "name", "rss_mb", "cpu_pct"}],                          # top N by RSS
 "top_vram": [{"pid", "name", "vram_mb"}]}                                    # from NVML compute+graphics procs, [] if unknown
```
Process `name`: prefer a readable name (comm, or basename of argv[0]; for python/node/java-style interpreters
append the script/module basename, e.g. "python3 train.py"), max ~40 chars.

`history(seconds, points)` returns downsampled series for plotting/inspection:
`{"interval_s": float, "ts": [...], "cpu_pct": [...], "mem_used_mb": [...], "gpu_util_pct": [...],
  "vram_used_mb": [...], "cpu_temp_c": [...], "gpu_temp_c": [...]}` (GPU series refer to GPU 0; lists may hold None).

`changes(client)` — the core feature. Each `client` (arbitrary string id, e.g. "claude:<session>") has a
baseline = the smoothed values last reported to that client. Returns `None` when nothing substantial changed
since that client's baseline; otherwise returns
`{"since_s": seconds since baseline, "items": [{"metric", "from", "to", "unit", "kind": "delta"|"crossed_up"|"crossed_down",
  "detail": short str}], "snapshot": <snapshot(top=3)>}` and (unless `peek`) moves the baseline to the current values.
First call for an unknown client sets the baseline and returns None (unless `force`, which returns the full
snapshot wrapped in the same shape with `items == []`). Compare SMOOTHED values (mean over ~10 s) so a 2 s spike
does not trigger. Default thresholds (keep them in `DEFAULT_THRESHOLDS`, overridable via constructor):
- RAM used: delta >= 2048 MB, or crossing 85 % / 95 % of total (either direction, with 3-point hysteresis)
- swap used: delta >= 1024 MB
- VRAM used (per GPU): delta >= 1024 MB, or crossing 90 %
- CPU usage (smoothed): delta >= 25 points, or crossing 90 %
- GPU util (smoothed): delta >= 30 points
- CPU temp / GPU temp: delta >= 12 °C, or crossing 80 °C / 90 °C
- any NVMe temp crossing 70 °C
For each item add a `detail` naming the likely responsible process when it makes sense (top CPU process for
cpu, top RSS for RAM, top VRAM for VRAM), e.g. "top: python3 train.py 9.8 GB". Keep baselines for at most
200 clients (drop least recently used).

`events(since_id)` — the sampler itself also records global threshold events (same crossing rules as above,
plus "delta" items measured against a 60 s-old smoothed value) into a ring buffer of 200 entries:
`{"id": monotonically increasing int, "ts", "text": one-line human text, "items": [...]}`.

`format_snapshot` example output (exact style is yours, keep it this dense):
```
CPU 12% (avg 9%, max core 54%, 52°C) | RAM 6.1/30.5 GB (20%) | swap 0 | load 1.2
GPU RTX 4070 SUPER 15% | VRAM 0.3/12.0 GB (3%) | 42°C | 6 W | fan 0%
top cpu: gnome-shell 14%, claude 9%, firefox 4% | top ram: firefox 2.1 GB, claude 0.9 GB | top vram: gnome-shell 210 MB
```

Tests (`tests/test_perf.py`, stdlib `unittest`, runnable with `python3 -m unittest tests.test_perf -v` from
the repo root): cover snapshot shape on the real machine, cost of a sample (< 50 ms wall), the change-detection
logic with an injectable/fake sample source (delta, crossing with hysteresis, smoothing ignores a single spike,
per-client independence, peek, LRU), history downsampling, and formatters. Design the class so the raw reader
is injectable for tests (e.g. `PerfSampler(reader=...)` extra keyword is fine).

Also runnable standalone for a quick look: `python3 -m pcctl.perf` prints `format_snapshot` once; `--watch`
loops; `--json` dumps the snapshot.

Deliver working, tested code. Run the tests and the standalone command yourself and fix what fails.
Finish with a short summary of what you built and anything notable (e.g. which NVML calls are used).
