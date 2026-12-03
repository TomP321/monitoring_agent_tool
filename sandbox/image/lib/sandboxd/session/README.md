# sandboxd session

Start and supervise the programs that make up one sandbox workstation, with or without a desktop.
It reads the process configuration and account output, writes service logs and the session environment.

`sandbox-session` creates a single `Session` state with configuration, shutdown event, output lock and
environment tables. It calls the account, graphics, service and pcctl programs.

## Modules

- `__init__`: exports the entry point, state and configuration.
- `configuration`: frozen workstation settings.
- `context`: session state, synchronized log output and readiness wait.
- `graphics`: graphics/driver detection and CUDA compatibility message.
- `settings`: desktop preferences, accounts, pcctl registration and environment.
- `services`: supervised process state, output pumping, readiness and stopping.
- `service`: service order, startup, signal handling and restart loop.

## Settings

| Environment | Default | Meaning |
| --- | --- | --- |
| `XDG_RUNTIME_DIR` | `/run/user/<uid>` | Runtime files and session bus. |
| `XDG_CONFIG_HOME` | `~/.config` | Configuration directory. |
| `SANDBOX_RESOLUTION` | `1920x1080` | Virtual monitor resolution. |
| `SANDBOX_MCP_LISTEN` | `0.0.0.0:8765` | MCP address; empty disables the gateway. |
| `SANDBOX_PCCTL` | `pcctl` | pcctl executable. |
| `SANDBOX_ACCOUNTS` | `sandbox-accounts` | Account attachment executable. |
| `SANDBOX_LOG_DIR` | `~/.local/state/sandbox/logs` | Service logs. |
| `SANDBOX_DESKTOP` | `1` | Enable desktop if GNOME Shell is available. |
| `SANDBOX_SYSTEM_BUS_CONF` | `/etc/sandbox/system-bus.conf` | Optional system bus configuration. |
| `SANDBOX_POINTER_GLIDE_MS` | `300` | Pointer glide duration. |
| `SANDBOX_TASK_WINDOW` | `maximized` | Task terminal window mode (0 disables it). |

Paths supplied externally retain their spelling in the session environment. The system bus socket uses
`/run/dbus/system_bus_socket` if writable, otherwise the runtime directory.

## Formats and invariants

- Trace collector first, then system bus if needed, session bus, and (desktop only) PipeWire,
  WirePlumber and GNOME Shell. Start pcctld before recording, and usage and MCP after their dependencies.
  Remove stale sockets from a previous killed container. Headless Qt uses offscreen mode.
- A service combines stdout/stderr into its own append-only log and the container log. A vital service
  exiting ends the session with the child's return code (or 1 if there is no child status); other services
  restart with increasing backoff, reset after sustained uptime.
  Readiness has a deadline; an optional after-start action failing must not end the session.
- Set the desktop not to show overview/hot corners on first interaction. Allow longer Mutter responsiveness
  checks for software rendering, and a visible cursor for recordings. CUDA toolkit newer than the host driver
  is reported because programs can otherwise silently fail; log the active graphics renderer for diagnosis.
- Register pcctl's MCP server, journal hooks and notes; merge missing settings without discarding user values.
  The glide and task terminal make pointer movements and shell work visible in recordings. Headless tasks
  disable task windows and retain terminal records.
- Mutter's Xwayland display and private Xauthority file are propagated to programs outside its process tree.
  Wait for the desktop to settle and consume the initial pointer event before agents use it. Keep the pcctl
  desktop session open so the virtual keyboard exists when applications launch.
- `<runtime>/sandbox.env` is a key-value shell environment file for shells outside this process (including
  exec and SSH), with display, bus and attached accounts. Account output is read from the attachment program.
