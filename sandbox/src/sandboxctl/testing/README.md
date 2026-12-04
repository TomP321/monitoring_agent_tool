# sandboxctl testing

Run ordinary fixture jobs against a running sandbox and check answers and output files.
The CLI calls this package; its HTTP client uses the sandbox's public API and writes test reports locally.

## Modules

- `__init__`: package marker.
- `runner`: select jobs, check the deployment, run jobs concurrently and write reports.
- `remote`: HTTP connection settings, MCP session state and JSON-RPC requests.
- `preflight`: health, authorization, tool, recording and outside-journal checks.
- `jobs`: deterministic prompts, expected outputs and optional attachment/check functions.
- `results`: job execution, polling, answer and file validation.

## Settings and formats

`SANDBOX_API_KEY` (unset by default) supplies the key for `--url` or overrides a deployment key.
The deployment address is read from `SERVER_NAME` and `HTTPS_PORT` in the current `.env`;
`NGINX_USE_LOCAL_CA=1` selects the local CA. The key and CA come from the deployment files unless overridden. CLI defaults:
one concurrent job, 45 minutes per job, all ten jobs; `--quick` omits the agent jobs.
MCP uses JSON-RPC 2.0 and the session ID header; the client accepts JSON or the last message of an event stream.
HTTP status zero means the server was not reached. Output is the per-job report and summary in the test-results folder.

## Invariants

- A new proxy may still be making its certificate: on its first start it makes Diffie-Hellman parameters (up to a
  few minutes) before its local CA, so the runner waits up to 300 s for the CA, then retries the health check.
- The monitor may not yet have the recorder's first segment. Preflight waits for its recording status to become
  alive before judging it, and separately waits for the shell marker to appear in the outside journal.
- Each job has its own MCP session. When workers are occupied, retry until a slot opens; after a dropped
  connection, the task continues, so poll the result again. Closing the session requests removal of its container.
- A job passes only with an answer and all required nonempty output files; additional checks normalize
  decimal commas and typographic minus signs. Headless prompts omit desktop instructions.
- The sales attachment uses a fixed seed, seasonal and weekly variation and growth. Intentional anomalies:
  negative quantity, inflated price, missing quantity, invalid date, duplicate row and outlying quantity.
