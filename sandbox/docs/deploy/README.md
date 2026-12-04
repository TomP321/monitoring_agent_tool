# Deploying

[Quick start](../../README.md) · [guides](../README.md)

```
bash setup.sh root@VPS                 # prepare the VPS once
bash deploy.sh riskapp@VPS             # writes ~/sandbox/.env and exits 1
# On the VPS as riskapp: edit ~/sandbox/.env
bash deploy.sh riskapp@VPS             # init, start, checks
# Or on the VPS as riskapp: bash deploy.sh (same flow)
sandboxctl init DIR                    # by hand: write .env, fill it, then run init DIR --start
sandboxctl init DIR --local            # this computer only, https://localhost
```

Set `SERVER_NAME` to the public hostname and `CERTBOT_EMAIL` to your contact address.
For an IP or private hostname without public DNS, set `NGINX_USE_LOCAL_CA=1` instead; clients must trust
the local CA. `NGINX_STAGING=1` selects Let's Encrypt's staging server. All deployment settings are in
`.env`; edit `SERVER_NAME` and run `sandboxctl start DIR` (or deploy again) to change the domain.

A public domain needs: the name pointing to the host, ports 80 and 443 reachable (Let's Encrypt).
The command-line options of `init` override `.env` when creating a deployment: `--cuda`, `--headless`, `--image`, `--name`, `--https-port`, `--bind`, `--claude`, `--codex` (`--help`).

Download both scripts. Run [`setup.sh`](../../../scripts/setup.sh) as root once (Docker, user and group
`riskapp` with UID/GID 10001, root's SSH keys, the firewall open to SSH, 80 and 443).
Then run [`deploy.sh`](../../../scripts/deploy.sh) as `riskapp`, from your computer or on the VPS, to deploy
in `/home/riskapp/sandbox`. The first run creates only `.env` and exits 1; fill it and deploy again.
Neither script calls the other. Deploy refuses root and warns if the user's UID
is not 10001. The image's `agent` user and group have the same numeric IDs, so the host user owns the files
the containers write. Run deploy again to start the sandbox and repeat the checks; it ends with a summary
and exits 1 when a check failed. Its options: `bash deploy.sh --help` ([scripts](../../../scripts/README.md)).

## The folder

| | |
|---|---|
| `compose.yaml`, `.env` | the services and their settings (no secrets) |
| `docker/nginx/` | the pinned nginx-certbot image build context, base configuration, server template, routes and log rotation |
| `log/nginx/`, `log/letsencrypt/` | reverse proxy and certificate logs |
| `secrets/api_keys` | the sandbox's API keys, in clear, mode 600 |
| `secrets/accounts.env` | the agents' accounts, mode 600 |
| `records/` | the monitor's copies: journal, program starts, usage, tokens, videos |
| `sessions/` | one folder per MCP session |
| `test-results/` | what `sandboxctl test` got |
| `local-ca.pem` | `--local` only: the CA clients must trust (`connect` saves it) |

Configure `SANDBOX_IMAGE` for the image variant (including CUDA or headless), `COMPOSE_FILE` for
the GPU override (`compose.yaml:compose.gpu.yaml`), `SANDBOX_NAME` for the project name,
`BIND_ADDRESS`, `HTTP_PORT`, `HTTPS_PORT`, `SANDBOX_RESOLUTION`, `TZ`, `CLAUDE_LOGIN` and `CODEX_LOGIN`.
The generated template describes every default. Use `sandboxctl login` to change credentials on an
existing deployment.

Compose builds the reverse proxy from `docker/nginx/`; the image runs as `riskapp` (UID/GID 10001).
The upstream image expands only `SERVER_NAME` in the server template and uses that name for certificate
paths. The logs are rotated weekly and the certificate and local CA volumes persist across starts.
On the first start or upgrade of an older deployment, the old proxy configuration is replaced, the three
settings (`SANDBOX_DOMAIN`, `STAGING`, `USE_LOCAL_CA`) are renamed in place, and the certificate volumes
are transferred to 10001:10001. The old Compose file is saved as `compose.yaml.before-proxy`.
The original certificate files are preserved; if their old folder was named for the Compose project
rather than the host, the proxy needs to issue a certificate in the new host-named folder.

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
