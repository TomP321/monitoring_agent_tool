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

## Desktop contracts (Stage 3B)

`pcctl_desktop.json` was captured from the pre-refactor implementation with a fixed UTC clock
and 80-column help text. It captures top-level and per-command parser help (including aliases),
fixed telemetry snapshots, change notes, thresholds and history, panel row/agent/meter rendering,
overlay D-Bus payloads recorded by a fake shell, and daemon responses to every RPC method with
desktop and service state replaced by fixtures. The ensure fixture uses an isolated temporary
home and fake executables on PATH, including gsettings and gdbus. It records command output, exit
statuses, file contents, modes and symlink targets before and after install, repeat install and uninstall.
Only fixture home and checkout paths are normalized. No real daemon or desktop is contacted.

The help text in `pcctl_desktop.json` was captured with Python 3.14's argparse and is compared only on
Python 3.14, since argparse formats the same parser differently on each version (3.12.3 on CI wraps and
spells options otherwise). On every version the test compares `parser`: each command's arguments, defaults,
choices and help strings as data, generated after the 3.14 help text matched the old code. The fixtures set 80 columns and UTC and fix the seed file modes
to make installation comparisons independent of the runner's umask. `pcctl_cli.json` was captured
from the original CLI source at HEAD and covers 30 client-backed invocations, their requests,
stdout, stderr, exit status and written frame bytes. It uses a fake client only.

`pcctl_daemon_variants.json` adds the original daemon's successful session, overlay, capture,
recording, clipboard image, window and performance response variants, plus a mixed action batch
and the exact bytes of a screenshot returned to a fixture file. The original dispatcher was
loaded separately from HEAD, with synthetic sensors, monitor, recorder, extension and journal.
It also drives the original and migrated stream request handler using in-memory byte streams, including
blank lines, malformed JSON, a non-object request, argument errors and a Unicode response. No socket
is opened.
