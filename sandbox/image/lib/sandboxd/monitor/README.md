# sandboxd monitor

Copy the sandbox's activity, execution, usage and session files to the monitor's own store and serve reports.
The sources are mounted read-only; the monitor's HTTP interface is read-only, with an unauthenticated health check.

`sandbox-monitor` constructs one `Monitor` state. A mirror loop polls the sources; HTTP handlers read the
stored records and a locked snapshot of live status. Gateway and journal functionality come from pcctl.

## Modules

- `__init__`: exports the entry point, state and configuration.
- `configuration`: frozen environment settings and source/retention constants.
- `context`: monitor state, status lock, events and log messages.
- `models`: token records, limit observations and video states.
- `tails`: incremental file copying and saved positions.
- `agent_usage`: incremental model request records.
- `videos`: video copy tracking, health and retention.
- `machines`: per-worker mirrored stores and polling.
- `records`: access to stored records and task/session state.
- `limits`: subscription limit readings and summaries.
- `tokens`: token aggregation and estimated API costs.
- `usage`: resource usage aggregation and text reports.
- `sessions`: mirror session directories and complete them.
- `session_media`: terminal recordings and screen video assembly.
- `service`: startup, mirror loop and HTTP server.
- `http`: read-only API routed through the installed gateway handler.

## Settings

| Environment | Default | Meaning |
| --- | --- | --- |
| `SANDBOX_MONITOR_SOURCE` | `/sandbox-home` | Workstation home mount. |
| `SANDBOX_MONITOR_STORE` | `/var/lib/sandbox-monitor` | Outside record store. |
| `SANDBOX_MONITOR_LISTEN` | `0.0.0.0:8766` | HTTP address. |
| `SANDBOX_MONITOR_KEEP_GB` | `50` | Video retention in decimal GB. |
| `SANDBOX_DESKTOP` | `1` | Whether recording is expected. |
| `SANDBOX_MONITOR_SESSIONS` | `<store>/sessions` | Completed session directories. |
| `SANDBOX_MONITOR_WORKERS` | `/workers` | Worker home mount; copies go to `<store>/workers`. |
| `SANDBOX_MONITOR_SESSION_QUIET_S` | `120` | Session completion quiet period. |
| `SANDBOX_PRICES` | `/usr/local/share/sandbox/prices.json` | Model price table. |
| `PCCTL_ROOT` | `/opt/pcctl` | Installed pcctl package. |
| `PCCTL_GATEWAY_KEYS`, `PCCTL_GATEWAY_KEY` | unset | Gateway authentication configuration. |

External paths retain their spelling for the historical literal prefix checks in the HTTP API.

## Formats and invariants

- Copy journal, exec, usage and limits as daily JSONL files under their source names; events go to
  `events.jsonl`. Tails persist inode and byte position in `.position`; resume only when the inode and size
  agree. Save the byte position after the last complete line, so a buffered partial line is read again
  after a restart. Follow rotations and report unexpected truncation or removal.
- Model transcripts are read incrementally from Claude projects and Codex sessions; `agents/.state.json`
  saves positions. Deduplicate Claude content blocks for the same request and repeated Codex counters.
  Token estimates use model prices; limit summaries use the last reading before the period as baseline,
  or the latest used percentage if a window reset.
- Mirror every second; poll agents every tenth iteration, sessions every fifth and video every third.
  Poll removed workers one last time and stop following them after the quiet threshold. Usage is considered
  silent after 90 seconds. The status lock protects updates and the snapshot returned to readers.
- Copy growing videos at most every ten seconds, finalize unchanged files after 90 seconds, and retain both
  versions when a final recording changes. Record unexpected removal of a growing video; the recording is
  alive when the newest watch frame is less than 45 seconds old. Copy through a .part file before replacing.
- Session folders retain the gateway metadata and transcript, copied screenshots and logs. Completion waits
  for active calls and the session/task container to finish. Use the exact session span for requests and
  limit observations; subscription windows include usage by other tasks on the same account.
  Create terminal casts, text, and HTML playback, and assemble screen video from continuous segments.
  Pending video is retried until available, with a limit of about one hour. Headless sessions have terminal records.
- HTTP endpoints and formats remain those of the existing monitor API: status, log, exec, events, usage,
  limits, agents, recordings and sessions. Sort journal operations by start time, not append time; a long
  operation is written when it ends. The HTTP handler is built on the real gateway base at runtime;
  the typed handler describes its overrides without inheriting stub implementations at runtime. Unlike the
  launcher token API, it reuses the gateway digest-key loading/reload, file/range responses and errors.
