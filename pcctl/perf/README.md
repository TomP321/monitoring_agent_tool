# Performance telemetry

Read Linux CPU, memory, process, temperature and GPU counters, smooth readings and track changes.
The daemon supplies snapshots, history, events and client-specific notes; the standalone entry point prints readings.

- `common`: shared reading types and conversions, default thresholds and time windows.
- `linux`: Linux procfs and sysfs readers, process name rendering.
- `gpu`: native NVIDIA NVML counters and the nvidia-smi CSV fallback.
- `reader`: Linux sensor and process cache state, sampling.
- `thresholds`: threshold levels, hysteresis, crossing and delta detection.
- `sampling`: worker lifecycle, snapshots, history, baselines and events.
- `sampler`: typed sampler state and compatibility entry points.
- `formatting`: historical human-readable snapshot and change-note format.
- `__main__`: standalone command.

The daemon supplies `perf_interval_s` (2 s) and `perf_thresholds` (empty overrides) from its configuration;
it rate-limits notes using `perf_alert_min_interval_s` (20 s). The sampler normally keeps 30 minutes of
history, scans processes every four seconds, smooths threshold metrics over 10 seconds, and uses a
60-second reference for global delta events. Process counters are cached by PID and start time;
CPU tick percentages follow Linux's inclusion of guest time in user and nice ticks. A missing counter
is represented by null, never zero. A newly visible sensor establishes a baseline without alerting.
The last 200 global events and 200 client baselines are retained; client baselines use least-recently-used eviction.

Thresholds, units, and the JSON snapshot/history/event formats are defined by the legacy contract.
The lock serializes sampling and reads, and the thread lifecycle has its own lock. GPU process
allocations appearing in both compute and graphics lists are counted once; NVML retries a growing
process list and warms the utilization and power counters at initialization. The native library is
loaded only when constructing a real reader. Its dynamic function pointers and return values use
Any at the ctypes boundary; the required ctypes `_fields_` attributes are library-defined.
If NVML cannot initialize, the fallback command reports GPU-level readings without process allocations.
A failed sensor read logs one line and leaves that reading unavailable (or retains the last process
rankings); the other sensors are sampled independently. An unexpected sample failure does not stop the thread.
