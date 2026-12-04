# sandboxd launcher

Receive gateway requests and manage task and session worker lifecycles through the container engine.
The launcher's HTTP API returns worker and turn state; persistent state and worker homes live in mounted volumes.

`sandbox-launcher` constructs one `Launcher` state from configuration and serves the HTTP handler and reaper.
Functions call the injected Docker client and the persistent record helpers.

## Modules

- `__init__`: exports the entry point, state and configuration.
- `configuration`: frozen environment settings and forwarded worker settings.
- `context`: launcher state, lock, live table, worker phases, token reading and logging.
- `docker`: Docker HTTP transport and request protocol.
- `models`: typed container listing.
- `containers`: container, exec and network operations.
- `logins`: prepare homes and synchronize renewed credentials.
- `workers`: persistent task state and worker lifecycle.
- `service`: startup and periodic reaper.
- `http`: request routing, authentication and response formatting.

## Settings

Let `project` be the configured project name.

| Environment | Default | Meaning |
| --- | --- | --- |
| `SANDBOX_PROJECT` | `sandbox` | Project and worker name prefix. |
| `SANDBOX_IMAGE` | empty | Worker image; required to serve. |
| `DOCKER_SOCKET` | `/var/run/docker.sock` | Engine socket. |
| `SANDBOX_LAUNCHER_LISTEN` | `0.0.0.0:8767` | HTTP listen address. |
| `SANDBOX_LAUNCHER_TOKEN_FILE` | `/etc/sandbox/launcher/token` | Gateway authorization token. |
| `SANDBOX_TASKS_VOLUME` | `<project>_tasks` | Task folder volume. |
| `SANDBOX_WORKERS_VOLUME` | `<project>_workers` | Worker home volume. |
| `SANDBOX_WORKERS_NETWORK` | `<project>_workers` | Task network. |
| `SANDBOX_LAUNCHER_TASKS` | `/tasks` | Task mount. |
| `SANDBOX_LAUNCHER_WORKERS` | `/workers` | Worker home mount, including .launcher state. |
| `SANDBOX_LAUNCHER_HOME` | `/sandbox-home` | Main workstation home. |
| `SANDBOX_MAX_WORKERS`, `SANDBOX_MAX_SESSIONS` | `6`, `6` | Separate task/session container caps. |
| `SANDBOX_WORKER_IDLE_S`, `SANDBOX_SESSION_IDLE_S` | `300`, `1800` | Idle removal thresholds. |
| `SANDBOX_WORKER_CPUS` | `0` | CPU quota (0 means all). |
| `SANDBOX_WORKER_MEMORY`, `SANDBOX_WORKER_SHM` | `8g`, `2g` | Worker memory/shared memory. |
| `SANDBOX_WORKER_RUNTIME`, `SANDBOX_WORKER_GPU` | empty | Optional runtime and GPU request. |
| `SANDBOX_WORKER_START_S` | `180` | Readiness deadline. |
| `SANDBOX_MAIN_SERVICE` | `sandbox` | Main Compose service. |

The worker environment forwards only configured entries from `PASS_ENV` in `configuration.py`:
account credentials, unattended mode, agent model/effort and watch settings (see [image settings](../README.md#settings)),
resolution and task window (see [session settings](../session/README.md#settings)), and TZ (inherited time zone).
External paths retain their original spelling for logs, environment and literal checks.

## Formats and invariants

- Docker API v1.45; command output may be a multiplexed binary stream rather than JSON.
  The HTTP API serves `/healthz`, `/workers`, `/task/<id>`, `/turn`, `/session` and `/session/end`.
  Authorization uses the token file, reread per request; startup requires at least 16 characters.
- `<workers>/.launcher/<id>.json` records starts, turns, current container and removal; task IDs and session
  UUIDs select the existing naming scheme. The task prompt must exist before starting a turn.
- The lock serializes slot checks/creation and phase transitions. `make_room` runs before the locked
  creation section because removal also takes the lock. Set STARTING before container creation, not after:
  a reaper scanning Docker during creation must not remove a newly created container. The caller marks RUNNING
  after recording the turn or session; stop uses STOPPING while removal is in progress.
- An idle worker may give up its slot under the cap; tasks must have finished, sessions must be idle at least
  120 seconds. The reaper checks every 10 seconds and periodically removes orphan session networks.
- Worker homes persist across replies; the first start prepares the task mount and account files. Login copies
  are synchronized using the newest renewable login, including before removal or a later reply. New volumes
  are assigned to the agent user (UID/GID 10001), matching the VPS host user `riskapp` so the host can manage
  the files. Prepare the host once with `setup.sh` as root, then run `deploy.sh` as `riskapp`. Worker tmpfs and
  readiness checks use the configured identity. On start, an existing worker home with a mismatched owner
  is recursively reassigned without following symlinks, retaining its contents.
- Tasks use their shared worker network; sessions use a separate network and their own gateway connection.
  Worker resources and container requests retain the existing format, including CDI or NVIDIA GPU requests.
