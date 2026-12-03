# Daemon

pcctl daemon: one long-lived process shared by every agent/CLI client.

It owns the Mutter session (so screenshots are instant and several agents can coexist), samples system
performance continuously, and serves newline-delimited JSON requests on a private Unix socket.

- `state`: daemon state, initialization, compatibility RPC entry points.
- `models`: request-local context, logging and caller errors.
- `keymap`: GDK keymap cache and accessibility fallback.
- `transport`: Unix socket request handling, dispatcher and loop lifecycle.
- `journal_records`: activity attribution and tracker updates.
- `geometry`: monitor cache, pointer coordinates and request monitor selection.
- `status`: ping, status, agent hooks, session and overlay requests.
- `screens`: screenshot, recording and clipboard requests.
- `actions`: sequential action dispatch with step-by-step journaling.
- `windows`: extension window requests and restoring windows before moving them.
- `telemetry`: performance requests and per-client change rate limits.

The configuration snapshot supplies socket and state paths, and settings to the desktop, recorder,
overlay, journal and telemetry. The socket is private to the user and transports newline-delimited
JSON: request id, method and params, then result or error with the same id. The standard-library
request handler obtains the peer PID from the kernel. Invalid JSON, unknown methods, argument errors
and desktop errors retain their response texts. Each request thread has independent journal context;
input steps journal individually and release held input on failure. The layout cache lives five seconds
with no open session. The focused window is obtained from the extension; a missing extension is tolerated.
The GDK keymap lookup runs on the main loop, caches results for five seconds, and falls back to the
accessibility indicator for the active group. The daemon remains usable if the telemetry module cannot
load. On shutdown it stops recordings, clears the indicator and closes the desktop session before
removing its socket. The PyGObject main loop, GDK display, Gio settings and AT-SPI nodes use Any at
the unstubbed boundaries; all are imported on demand.
