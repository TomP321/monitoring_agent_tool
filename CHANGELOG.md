# Changelog

## Unreleased

Added
- `benchmark/`: the ten jobs of `sandboxctl test` done by the default models (Claude Code with Opus 5.5,
  Codex with GPT-6.2 Sol): time, cost at API prices, a blind quality review, each job as a sped-up GIF, and the
  ten task texts. The README has an architecture map of the sandbox.

Changed
- The repository is now `TomP321/pcctl` (GitHub redirects the old address). The README shows a GIF of a real
  run under each command.

Fixed
- `pcctl perf --watch` ends quietly on Ctrl+C instead of printing a traceback, and prints each reading at once
  when its output is a pipe.

## 1.7.0

A deployment's settings live in its `.env`; its reverse proxy is an nginx image built in the deployment.

Changed
- Breaking: `deploy.sh` takes no settings any more (`deploy.sh [riskapp@VPS] [--dir DIR] [--no-test]`). Its
  first run writes `DIR/.env` from a commented template and stops; fill it (`SERVER_NAME`, `CERTBOT_EMAIL`, or
  `NGINX_USE_LOCAL_CA=1` with an IP) and run it again. `sandboxctl init DIR` does the same, and reads an
  existing `.env`, keeping its comments; command-line options still override it.
- Breaking: `.env` keys `SANDBOX_DOMAIN`, `STAGING`, `USE_LOCAL_CA` are now `SERVER_NAME`, `NGINX_STAGING`,
  `NGINX_USE_LOCAL_CA`. Changing `SERVER_NAME` and running `sandboxctl start DIR` moves the sandbox to the new
  name with a new certificate.
- Breaking: the proxy is built from `DIR/docker/nginx/` on the pinned `jonasal/nginx-certbot` image: user
  `riskapp` (10001), `nginx.conf` with the API-key maps, `nginx.conf.template` expanded with `SERVER_NAME` at
  start, `routes/*.conf`, `crond` and `logrotate` for the logs in `DIR/log/nginx` and `DIR/log/letsencrypt`.
  The HTTPS server is the default one, so a client that comes by IP address without SNI is served.
  `nginx/user_conf.d/` is gone; the certificate folder is named after `SERVER_NAME`.
- `deploy.sh` also checks `https://SERVER_NAME` (a warning while DNS does not point there yet).
- `sandboxctl start` and `upgrade` move an older deployment to this layout once: the `.env` keys renamed, the
  proxy service of `compose.yaml` replaced (the old file kept as `compose.yaml.before-proxy`), the certificate
  and local-CA volumes given to 10001, so clients keep trusting the same CA.
- `sandboxctl remove` also deletes the proxy image built for the deployment.
- Fixed: the ownership check no longer creates the `workers` volume outside Compose (Compose warned about it
  on every start).

## 1.6.0

One user id on the host and in the containers, and two scripts with one job each. Upgrade an existing
deployment with `sandboxctl upgrade DIR`: it gives its files to the new user id before starting.

Changed
- Breaking: the image's agent user and group now use UID/GID 10001 instead of 1000.
- Breaking: `setup.sh` prepares the VPS as root once (including remote `root@VPS`); `deploy.sh` deploys
  separately as `riskapp`. Neither script starts the other.
- Breaking: the VPS host account and group are named `riskapp` and use UID/GID 10001, matching the
  containers so the host user owns their output files.
- `sandboxctl start` and `upgrade` migrate mismatched persistent volumes and output directories to the
  selected image's UID/GID and update old runtime tmpfs entries before starting; existing worker homes
  retain their contents. `remove` uses the deployment image as root to delete files the caller cannot.

## 1.5.0

The whole repository is rewritten to typed, modular Python that follows [`CLAUDE.md`](CLAUDE.md), with every
interface unchanged: the activity journal, the daemon's socket protocol, the MCP tools, the task and session
folders, the hooks, the HTTP endpoints, the files `sandboxctl init` writes, and every command's output. Golden
files captured from the old code hold them.

Code
- `sandboxctl` is a package of typed modules (`sandbox/src/sandboxctl`), still shipped as one file that runs on
  Python 3.9.
- The eight Python programs in the sandbox image share the typed `sandboxd` package.
- `pcctl` is split into packages (journal, agents, MCP server, HTTP gateway, tasks, desktop, daemon, recorder,
  perf, panel, ensure, cli); `pcctl/config.py` is now `pcctl/configuration.py`.
- A README per package; one formatter and rule set (`pyproject.toml`), `mypy --strict`, and
  `tests/test_rules.py` for the naming and comment rules. `CLAUDE.md` and `AGENTS.md` hold the rules.

Scripts
- `scripts/`: `install.sh` moves here; new `setup.sh` prepares a Debian or Ubuntu VPS as root (Docker, a user
  `sandbox`, the firewall); `deploy.sh` runs it when started as root, deploys as that user, checks the sandbox
  and ends with a summary (exit 1 when a check failed). `bash deploy.sh root@VPS ...` stays one command.

Sandbox
- `sandboxctl start` remakes the proxy's local-CA certificate when an abrupt shutdown left it unusable.
- `task.json` gains `pid_start`, the start time of the agent's process (a `task.json` without it is read as
  before).

Fixed
- The launcher could remove a task or session container between its creation and its start.
- `sandboxctl test` gave up on a proxy still making its first certificate (it now waits up to 300 s), and could
  report the screen recording as stopped before the monitor had seen its first file.
- `sandboxctl init --no-start` works on a machine without Docker again.
- Disabling an agent login clears its stored credentials.
- `sandboxctl key sync` rejects malformed key records and names before writing.
- `sandboxctl audit --platform` selects the requested platform for every inspection.
- The cubic-equation test checks the signs of all three roots.
- The monitor resumes from the last complete journal line.
- A vital service's exit status is propagated by the session.
- Malformed numeric sandbox settings log a warning and use their defaults.
- Recorder pruning tolerates segments disappearing during size checks.
- Usage sampling tolerates missing or malformed memory counters.
- A failed daemon connection closes its socket.
- Malformed HTTP MCP parameters return a JSON-RPC error.
- `pcctl log -f` loses no line when the journal rotates.
- Local task liveness checks the process start time as well as the PID.
- Task terminal casts restore the previous terminal dimensions.
- `pcctl ensure --check` writes nothing.
- `pcctl hook --help` prints the hook usage.
- A failing performance sensor no longer stops the other readings.
- The recorder's bus and the daemon's final overlay update log unexpected errors and go on.

## 1.4.0

Sandbox

- Images for Apple Silicon: `cpu` and `cpu-headless` are built for x86_64 and ARM64.
- Headless images (`cpu-headless`, `cuda-headless`): no desktop; tasks are recorded as terminal sessions.
- Every release has its own image tags that never change (`1.4.0-cpu`, ...); `sandboxctl init` uses them.
- `sandboxctl start`, `stop`, `status`, `logs`, `upgrade`, `remove`.
- `sandboxctl test`: checks a sandbox from outside, then gives ten jobs to the agent inside.
- `sandboxctl init --cuda` and `--headless` choose the image; `--gpu` works with CDI devices.
- `deploy.sh`: one command for a VPS.
- At the limit, the container idle the longest makes room for a new task or session.
- `SANDBOX_WORKER_RUNTIME`: a sandboxed container runtime (gVisor) for tasks and sessions.
- `sandboxctl connect` prints the configuration for Claude Desktop.

pcctl

- `install.sh`: install or update on a GNOME/Wayland desktop with one command.
- `pcctl uninstall`: the reverse of `ensure`; other people's hooks, permissions and notes are left alone.
- `pcctl task-run` keeps its own start-up errors next to the turn.
- The daemon no longer aborts where a GSettings schema is missing.

Repository

- Apache-2.0 license, security policy, CI on both architectures, releases built by GitHub Actions with build
  attestations.

## 1.3.1

- Every MCP session and every task of the sandbox in a container of its own.
