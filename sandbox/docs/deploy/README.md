# Deploying

[Quick start](../../README.md) · [guides](../README.md)

```
bash setup.sh root@VPS                                                          # prepare the VPS once
bash deploy.sh riskapp@VPS --domain sandbox.example.org --email you@example.org  # init, start, checks
bash deploy.sh riskapp@VPS                                                       # no domain: its IP and a local CA
sandboxctl init DIR --domain sandbox.example.org --email you@example.org --start # by hand, on the server
sandboxctl init DIR --local                                                      # this computer only, https://localhost
```

A public domain needs: the name pointing to the host, ports 80 and 443 reachable (Let's Encrypt).
Options of `init`: `--cuda`, `--headless`, `--image`, `--name`, `--https-port`, `--bind`, `--claude`, `--codex` (`--help`).

Download both scripts. Run [`setup.sh`](../../../scripts/setup.sh) as root once (Docker, user and group
`riskapp` with UID/GID 10001, root's SSH keys, the firewall open to SSH, 80 and 443).
Then run [`deploy.sh`](../../../scripts/deploy.sh) as `riskapp`, from your computer or on the VPS, to deploy
in `/home/riskapp/sandbox`. Neither script calls the other. Deploy refuses root and warns if the user's UID
is not 10001. The image's `agent` user and group have the same numeric IDs, so the host user owns the files
the containers write. Run deploy again to start the sandbox and repeat the checks; it ends with a summary
and exits 1 when a check failed. Its options: `bash deploy.sh --help` ([scripts](../../../scripts/README.md)).

## The folder

| | |
|---|---|
| `compose.yaml`, `.env` | the services and their settings (no secrets) |
| `secrets/api_keys` | the sandbox's API keys, in clear, mode 600 |
| `secrets/accounts.env` | the agents' accounts, mode 600 |
| `records/` | the monitor's copies: journal, program starts, usage, tokens, videos |
| `sessions/` | one folder per MCP session |
| `test-results/` | what `sandboxctl test` got |
| `local-ca.pem` | `--local` only: the CA clients must trust (`connect` saves it) |

Newer images: `sandboxctl upgrade DIR`. When starting a deployment with the new image, `sandboxctl start`
and `upgrade` check the owners of persistent volumes and existing output directories, migrate mismatched
trees from the old UID/GID 1000 (or another owner) to 10001, and update the runtime tmpfs in Compose.
When the identity changes, the old services and worker containers are stopped before changing ownership.
Worker homes keep their data. A deployment still using the old image retains that image's UID.
Delete everything: `sandboxctl remove DIR`; when the invoking user cannot remove the output files, the
deployment image removes them as root before the directory is deleted.
After an abrupt shutdown, `sandboxctl start DIR` also remakes a local-CA certificate the proxy can no longer
load.

## Accounts

```
sandboxctl login DIR                  # asks for both agents: subscription, API key, or none
sandboxctl login DIR codex --method api-key
sandboxctl login DIR --status
```

| In `secrets/accounts.env` | |
|---|---|
| `CLAUDE_CODE_OAUTH_TOKEN` | a Claude subscription as a token (`claude setup-token`) |
| `ANTHROPIC_API_KEY`, `OPENAI_API_KEY` | API keys |
| `SANDBOX_CLAUDE_MODEL`, `SANDBOX_CODEX_MODEL` | the models (default `claude-opus-5-5`, `gpt-6.2-sol`) |
| `SANDBOX_CLAUDE_EFFORT`, `SANDBOX_CODEX_EFFORT` | their effort (default: the model's) |

The agents inside can read the login they use: give a sandbox an account you accept to lend them.

## API keys

```
sandboxctl key DIR add laptop [--rotate]      sandboxctl key DIR list [--show]      sandboxctl key DIR revoke laptop
```

A request carries the key as `Authorization: Bearer <key>` or `X-API-Key: <key>`. nginx checks it; the gateway
checks it again against SHA-256 digests, so agents inside cannot read the keys. To choose the key yourself:
`export SANDBOX_API_KEY=...` before `init` (later: `sandboxctl key DIR sync`).

## Limits (`.env`, then `sandboxctl start DIR`)

| | Default |
|---|---|
| `SANDBOX_WORKER_MEMORY`, `SANDBOX_WORKER_CPUS` | 8g, no limit: per container of a task or session |
| `SANDBOX_MAX_WORKERS`, `SANDBOX_MAX_SESSIONS` | 6, 6: at once |
| `SANDBOX_WORKER_IDLE_S`, `SANDBOX_SESSION_IDLE_S` | 300, 1800: seconds before an idle one is removed |
| `SANDBOX_RESOLUTION` | 1920x1080 |
| `SANDBOX_WORKER_RUNTIME` | Docker's default. `runsc` runs tasks and sessions under gVisor, away from the host's kernel (the runtime must be installed on the host; not tried with the desktop images yet) |

When Docker has less than 24 GB, `init` writes smaller memory and counts.
