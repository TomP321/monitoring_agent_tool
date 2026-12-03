# Changelog

## Unreleased

- Fixed: disabling an agent login clears its stored credentials.
- Fixed: `sandboxctl key sync` rejects malformed key records and names before writing.
- Fixed: `sandboxctl audit --platform` selects the requested platform for every inspection.
- Fixed: the cubic-equation test checks the signs of all three roots.
- Fixed: the monitor resumes from the last complete journal line.
- Fixed: a vital service's exit status is propagated by the session.
- Fixed: malformed numeric sandbox environment settings log a warning and use their defaults.
- Fixed: recorder pruning tolerates segments disappearing during size checks.
- Fixed: usage sampling tolerates missing or malformed memory counters.
- Fixed: a failed daemon connection closes its socket.
- Fixed: malformed HTTP MCP parameters return a JSON-RPC error.
- Fixed: `pcctl log -f` holds the replacement journal open while draining the old inode.
- Fixed: local task liveness checks the process start time as well as the PID (new field `pid_start` in
  `task.json`; a `task.json` without it is still read as before).
- Fixed: task terminal casts restore the previous terminal dimensions.
- Fixed: `pcctl ensure --check` does not create the state directory.
- Fixed: `pcctl hook --help` prints the hook usage.
- Fixed: a failing performance sensor no longer stops the other readings.
- Fixed: recorder bus acquisition and the daemon's final overlay update contain unexpected exceptions.

- `sandboxctl start` remakes the proxy's local-CA certificate when an abrupt shutdown left it unusable.
- pcctl's core and its sandbox side (configuration, journal, hooks, agents, MCP server, HTTP gateway, tasks,
  session records) are typed packages that follow `CLAUDE.md`; the journal, the socket protocol, the MCP tools,
  the task and session folders, the hooks and every command's output are unchanged, held by golden files.
  `pcctl/config.py` is now `pcctl/configuration.py`.

- Apply the repository rules to `sandboxctl` and `sandboxd`: explicit state, free functions, configuration snapshots,
  package documentation and mechanical rule checks, without changing their interfaces.

- The eight Python programs in the sandbox image share the typed `sandboxd` package; their interfaces and records
  are unchanged.
- Fixed: the launcher could remove a task or session container between its creation and its start.
- Fixed: `sandboxctl test` right after `start` could report the screen recording as stopped before the monitor
  had seen its first file.
- `CLAUDE.md` (and `AGENTS.md`): the rules for the code of this repository.
- `scripts/`: `install.sh` moves here; new `setup.sh` prepares a Debian or Ubuntu VPS as root (Docker, a user
  `sandbox`, the firewall); `deploy.sh` runs it when started as root, deploys as that user, checks the sandbox and
  ends with a summary (exit 1 when a check failed). `bash deploy.sh root@VPS ...` stays one command.
- `sandboxctl` is a package of typed modules (`sandbox/src/sandboxctl`), still distributed as one file that runs
  on Python 3.9; its behaviour and the files it writes are unchanged.
- One formatter and rule set for all the code (`pyproject.toml`).
- `sandboxctl init --no-start` works on a machine without Docker again.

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
