# HTTP gateway

MCP over HTTP with API-key authentication, remote session records, shell, files, tasks and journal tools.
The sandbox runs this gateway in the main workstation and optionally in individual session containers.

- `configuration`: limits, home and job locations, session-container setting.
- `definitions`: remote instructions and tool schemas.
- `auth`: parse clear and SHA-256 API key records.
- `models`: locked daemon connection and remote tool context.
- `state`: authentication, key-file refresh and session registry.
- `session`: per-client MCP dispatch, transcript and container lifecycle.
- `remote`: forwarding MCP calls and fetching container artifacts.
- `paths`: legacy file URLs and supervised session environment.
- `shell_tool`, `files_tool`, `task_tools`: remote tool dispatch.
- `http`: HTTP transport, health, MCP and file endpoints.
- `command`: listen address and HTTP server lifecycle.
- `__init__`: compatibility imports.

| Environment | Default | Meaning |
| --- | --- | --- |
| `PCCTL_GATEWAY_KEYS` | unset | Key file, re-read when its revision changes. |
| `PCCTL_GATEWAY_KEY` | unset | Comma or space separated API keys. |
| `PCCTL_GATEWAY_MAX_UPLOAD_MB` | 8192 | Maximum file upload in MiB. |
| `PCCTL_SESSION_CONTAINERS` | false | Forward non-task calls to a dedicated launcher-managed session. |
| `PCCTL_TASK_LAUNCHER`, `PCCTL_TASK_LAUNCHER_TOKEN_FILE` | unset | Launcher connection, shared with [tasks](../tasks/README.md). |

The listener defaults to `127.0.0.1:8765`. Without configured keys only loopback clients are accepted
unless `--no-auth` is specified. Keys can be clear strings or stored SHA-256 digests; invalid key files
fail closed during reload. The MCP body limit is 32 MiB. Session IDs are UUIDs; clients that omit one
share an anonymous session by key and peer. At most 64 sessions are retained, expiring after 12 hours.

- `POST /mcp` is JSON-RPC, `DELETE /mcp` closes a session, `GET /healthz` checks the daemon without auth.
  Malformed parameter objects or tool names/arguments return a JSON-RPC invalid-params error.
- `GET/HEAD/PUT /files/home/...` and `/files/root/...` retain the existing path and range rules; successful
  uploads are atomically renamed and journaled. `/s/<session>/files/...` relays to the session container.
- Daemon calls are serialized per session. Desktop view dispatch is serialized separately; long remote
  calls do not hold the view lock. A vanished session container is recreated and the call retried once.
- Remote shell output is capped at 30,000 characters and retains both ends; background output goes to
  the state directory's `jobs/`. Commands refresh the supervised session's environment file before running.
- The session folder uses [sessionlog](../sessionlog/README.md). The same tool reply and file-link shapes
  are consumed by sandboxctl's tests and monitor.
