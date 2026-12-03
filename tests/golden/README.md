# Legacy deployment fixtures

Generated from the pre-package `sandbox/sandboxctl` in Stage 1, using Python 3 and
`SANDBOX_DOCKER=/bin/false` (no Docker). Common arguments:

```
init DIR --name fixture --tz UTC --domain example.org --email a@example.org --claude none --codex none --no-start
```

The cases add no flags (`public`), `--local --https-port 9443 --http-port 9080`
(`local`), `--cuda --headless` (`cuda`), `--gpu` (`gpu`) or `--gpu` with a
fake engine reporting `nvidia.com/gpu=all` for `info` (`cdi`).
Only deterministic settings and configuration files are stored here; key files
and their permissions are checked separately.


## Image service contracts (Stage 2)

`sandbox_launcher.json` and `sandbox_monitor.json` were captured from the eight-program
image before the package migration. The launcher uses an in-memory Docker HTTP transport;
the monitor uses a synthetic headless home and in-memory HTTP requests. Neither fixture
uses Docker, opens a socket, or runs a desktop. Clocks and the session key are fixed,
temporary paths and inode numbers are normalized, and the launcher's Python version in
the HTTP Server header is omitted. The tests compare the packaged programs against
these captures, including exact request JSON, response bodies and headers, and the
contents of the copied records.

## pcctl core contracts (Stage 3A)

`pcctl_core.json` was captured from the pre-refactor code. The fixture fixes the clock and timezone, uses
a temporary journal and session directory, supplies a mock daemon and captures JSON-lines requests in memory.
It includes hook inputs, requests and printed responses, compact journal bytes, log filter and summary modes,
agent snapshot and formatted output, stdio MCP negotiation/tool list/errors, daemon request bytes, and the
session folder file contents (hex for byte-exact comparison). No real credentials or tasks are used.

`pcctl_remote.json` holds exact HTTP response bytes for authorization, health, MCP negotiation/list, errors,
file upload/download, range and HEAD requests, a missing relay and session deletion. It also includes
the exact task command lines, fake agent output files and task-view text.

`pcctl_extended.json` holds rotated journal files (including multibyte text), offline and malformed
hook events, a successful desktop MCP exchange with a mock daemon, launcher and worker HTTP requests,
a session file relay using an in-memory HTTP connection, task answer content, and log follow output.
All snapshots were compared to the implementation before this stage; the tests have no real sockets,
desktop calls or agent runs. Fixture paths are normalized or confined to temporary directories.
