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
