# sandboxd

Programs installed inside the sandbox image, called by the Python launchers in `sandbox/image/bin`.
They attach accounts, supervise the desktop and workers, sample activity and produce records for the monitor.

`sandbox-session` starts the programs used inside each workstation. The launcher and monitor run in their
own containers. The installed pcctl package supplies the gateway, journal and recording APIs.

## Modules

- `__init__`: package marker.
- `configuration`: frozen configuration for account attachment, tracing, recording, usage and limit records.
- `accounts`: account configuration and agent notes.
- `exectrace`: program-start datagrams and rotating records.
- `recorder`: continuous screen recording and local retention.
- `usage`: resource sample collection and rotation.
- `limits`: normalize subscription limit observations and print Claude's status line.
- `common`: JSON lines, atomic replacement, timestamps and byte sizes.
- `records`: typed views of gateway, launcher and usage records; historical JSON fields are preserved.
- `pcctl_api`: typed interface to the separately installed pcctl modules.
- [session](session/README.md): workstation startup and supervision.
- [launcher](launcher/README.md): task and session worker lifecycle.
- [monitor](monitor/README.md): outside record copies and read-only reporting.

## Settings

| Environment | Default | Meaning |
| --- | --- | --- |
| `PCCTL_ROOT` | `/opt/pcctl` | Installed pcctl package. |
| `SANDBOX_NOTES` | `/usr/local/share/sandbox/AGENT_NOTES.md` (headless: `AGENT_NOTES-headless.md`) | Agent notes source. |
| `SANDBOX_DESKTOP` | `1` | Select desktop or headless notes. |
| `SANDBOX_CLAUDE_MODEL`, `SANDBOX_CODEX_MODEL` | `claude-opus-5-5`, `gpt-6.2-sol` | Agent model preferences. |
| `SANDBOX_CLAUDE_EFFORT`, `SANDBOX_CODEX_EFFORT` | empty | Use model default effort if unset. |
| `SANDBOX_AUTONOMOUS` | false | Existing unattended account setting. |
| `SANDBOX_ENV_OUT` | unset | File to receive the attached session environment. |
| `CLAUDE_CODE_OAUTH_TOKEN`, `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `CODEX_AUTH_JSON` | unset | Credentials, with /run/secrets taking precedence. |
| `SANDBOX_EXEC_SOCKET` | `/run/sandbox/exec.sock` | Program-start datagram socket. |
| `SANDBOX_USAGE` | `1` | Enable resource sampling. |
| `SANDBOX_USAGE_INTERVAL_S` | `5` | Sample interval, at least one second. |
| `SANDBOX_USAGE_TOP` | `5` | Top CPU processes per sample. |
| `SANDBOX_WATCH` | `1` | Enable continuous recording. |
| `SANDBOX_WATCH_SEGMENT_S` | `300` | Segment length, at least 30 seconds. |
| `SANDBOX_WATCH_FPS` | `12` | Maximum frames per second. |
| `SANDBOX_WATCH_MAX_SIDE` | `1280` | Video longest side; 0 uses monitor resolution. |
| `SANDBOX_WATCH_FORMAT` | `mp4` | Recording format. |
| `SANDBOX_WATCH_KEEP_GB` | `10` | Local segment retention in decimal GB. |

## Formats and decisions

Malformed numeric environment settings in the recorder, usage sampler, monitor and launcher fall back
to their documented defaults with one log line per invalid setting.

- Account attachment reads secrets, Claude JSON and Codex JSON/TOML, writes agent settings and notes,
  and optionally a mode-0600 key-value environment file without printing credentials. Accounts are attached
  at container creation, not stored in the image; the home volume retains renewed logins. An existing Codex
  renewal takes precedence over the supplied initial login (plain JSON or base64). Model settings are applied
  at each start; an explicitly empty model leaves the agent choice in place. An account failure is logged
  without preventing session startup.
- `~/.local/state/sandbox/exec.jsonl` contains program starts from the dynamically linked executable
  tracing library. Statically linked programs do not announce themselves; dynamic children do. The socket
  accepts program notices from any user. Malformed datagrams are skipped, command text is redacted and limited
  to 4,000 characters, with original length recorded when longer. Rotation at 50 MB retains three old files;
  reopen the output when its inode changes or it vanishes.
- `~/.local/state/sandbox/usage.jsonl` contains cgroup memory, CPU and I/O, network, processes and optional GPU
  readings. Memory excludes reclaimable cache; CPU count uses quota then affinity, and memory falls back to
  host counters without cgroup v2. Process CPU percentage is relative to one core; keep the top CPU processes
  plus two by RSS. GPU readings cover the full card. Home usage is sampled every 300 seconds; records rotate at 20 MiB.
- `~/.local/state/sandbox/limits.jsonl` contains normalized five-hour and weekly windows, including reset times.
  Fractions and percentage observations are accepted. `sandbox-limits statusline` reads stdin;
  `record JSON` records an observation from the task runner.
- `~/Videos/pcctl/watch/` holds segmented watch recordings. Watch recording is independent of an agent's own
  recording. Retention keeps the newest segment even over budget; the outside monitor keeps its own copies.
  Recreate the destination folder when removed, and retry if recording fails or the daemon restarts.
- JSON readers skip malformed/partial lines. Wire documents retain legacy and vendor-specific fields; task state
  preserves unknown and absent optional fields. Atomic JSON writes retain the legacy temporary filename and
  formatting. The caller creates the parent and serializes concurrent writes. The pcctl import adapter uses
  typed protocols rather than importing desktop packages at module import.
