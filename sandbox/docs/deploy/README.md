# Deploying a sandbox: `sandboxctl init` in full

[Back to the quick start](../../README.md) · [all the guides](../README.md)

## Creating a deployment

On a VPS, [`deploy.sh`](../../deploy.sh) does all of this in one go: it installs Docker when it is missing,
opens ports 80 and 443 in `ufw` when that is active, downloads `sandboxctl`, runs `init` with the domain (or,
without one, with the VPS's address and a local CA) and starts the sandbox. Run on the VPS, or from your
computer as `bash deploy.sh root@VPS ...`; options it does not know go to `sandboxctl init`.

`sandboxctl start DIR`, `stop DIR` and `status DIR` switch a deployment on and off and show it (`stop` also
removes the containers of tasks and sessions; volumes, keys and records stay). On a machine where Docker has
less than 24 GB, `init` writes into `.env` smaller limits for those containers: half of the memory each
(`SANDBOX_WORKER_MEMORY`), and as many at once as fit plus one (`SANDBOX_MAX_WORKERS`, `SANDBOX_MAX_SESSIONS`).

On the machine that will host the sandbox only Docker is needed, plus the file `sandbox/sandboxctl` (one
Python file, standard library only). Run in a terminal, `init` asks what it needs:

```
sandboxctl init ~/sandbox1 --image tomp32/agent-sandbox:cpu      # :cuda and --gpu on a host with an NVIDIA card
```

1. **where** it is reached: on this machine to try it out (`https://localhost`, see below), or on a public
   domain (asks the domain and the e-mail for Let's Encrypt);
2. **how Claude Code logs in**: Claude subscription, Anthropic API key, or none;
3. **how Codex logs in**: ChatGPT subscription, OpenAI API key, or none;
4. whether to **start** it now; if so it starts (pulling the image the first time) and does the subscription
   logins right there: Claude shows a link to open in your browser and asks for the code it gives back,
   Codex shows a link and a one-time code to enter. The logins are stored in the sandbox's home volume.

API keys are typed without being shown and go to `secrets/accounts.env` (mode 600), never into the image.
Without a terminal the same answers are given as options:

```
ANTHROPIC_API_KEY=... OPENAI_API_KEY=... \
sandboxctl init ~/sandbox1 --image tomp32/agent-sandbox:cpu --domain sandbox1.example.org --email you@example.org \
                           --claude api-key --codex api-key --start
```

Later, to change how an agent logs in, log in again, or see what the sandbox has:

```
sandboxctl login ~/sandbox1                 # asks for both agents, applies, logs in
sandboxctl login ~/sandbox1 codex           # only Codex
sandboxctl login ~/sandbox1 --status
sandboxctl connect ~/sandbox1               # the commands to register it in Claude Code / Codex
```

`init` writes a self-contained directory (copy it to the host if you prepared it elsewhere):

| File | What |
|---|---|
| `compose.yaml` | three services: `sandbox` (the image), `monitor` (the same image, keeping the record) and `proxy` (nginx-certbot); volumes `home`, `letsencrypt`, `local_ca` — every volume has a name (the image declares no `VOLUME`, so nothing gets an anonymous one) |
| `records/` | the monitor's copies: journal, program starts, usage, agents' tokens, the videos (`records/videos/`, MP4) |
| `sessions/` | one folder per MCP session, `sessions/<uuid4>/` (see [monitoring](../monitoring/README.md#one-folder-per-session)) |
| `compose.gpu.yaml` | added with `--gpu`: gives the sandbox the host's NVIDIA card |
| `.env` | name, image, domain, address and ports, resolution of the virtual monitor, how each agent logs in |
| `nginx/user_conf.d/sandbox.conf` | the HTTPS server: certificate paths, API-key check, proxy to the gateway |
| `secrets/accounts.env` | the accounts (mode 600) |
| `secrets/api_keys` | the API keys in clear, for you (mode 600); `nginx/keys/` and `secrets/gateway/` are derived from it |

Requirements for Let's Encrypt: the domain resolves to the host and ports 80 and 443 reach it.

### Trying it on this machine

`sandboxctl init ~/sandbox-test --local` (or answer "on this machine") makes the same three containers for a
test: `https://localhost`, a certificate from a local CA, the proxy listening on 127.0.0.1 only, on ports
443/80 or, when those are taken, on the first free ones from 8443/8080; no domain, e-mail or open port needed.
Its name defaults to the name of its folder, so it can sit beside a real one. Once it runs, `sandboxctl connect`
saves the CA as `local-ca.pem` (and `local-ca-bundle.pem`, the system's CAs plus this one) and prints how
clients trust it:

```
NODE_EXTRA_CA_CERTS=~/sandbox-test/local-ca.pem claude              # Claude Code
SSL_CERT_FILE=~/sandbox-test/local-ca-bundle.pem codex              # Codex: it needs the bundle, or loses OpenAI
curl --cacert ~/sandbox-test/local-ca.pem ...
```

Throw it away with `docker compose down -v` in its directory.

### Accounts

Chosen by `init` / `sandboxctl login`, kept in `secrets/accounts.env` (or given as files in `/run/secrets/`),
applied by `sandbox-accounts` at every start:

| Variable | Account |
|---|---|
| `CLAUDE_CODE_OAUTH_TOKEN` | a Claude subscription as a token printed by `claude setup-token` (instead of the browser login) |
| `ANTHROPIC_API_KEY` | an Anthropic API key |
| `OPENAI_API_KEY` | an OpenAI API key, stored with `codex login --with-api-key` |
| `CODEX_AUTH_JSON` | a ChatGPT login copied from elsewhere: `base64 -w0 ~/.codex/auth.json`; used the first time only |
| `SANDBOX_AUTONOMOUS` | `1`: both agents act without asking for permission (the container is the boundary) |

Models: Claude Code runs **claude-opus-5-5** and Codex **gpt-6.2-sol**, both at the model's default effort; this
is set again at every start. Other choices go in `secrets/accounts.env`: `SANDBOX_CLAUDE_MODEL`,
`SANDBOX_CLAUDE_EFFORT`, `SANDBOX_CODEX_MODEL`, `SANDBOX_CODEX_EFFORT`. A `task` can also name a model.

A ChatGPT login is renewed by Codex as it is used: do not share one `auth.json` between machines that run at
the same time, log each sandbox in on its own. The agents inside can read the login they use: give a sandbox
an account you accept to lend to the agents working in it.

### API keys

```
sandboxctl key DIR add laptop        # prints a new key; takes effect at once (the proxy is reloaded)
sandboxctl key DIR add laptop --rotate
sandboxctl key DIR list [--show]
sandboxctl key DIR revoke laptop
```

To choose the key yourself instead of having one generated, put it in the environment as `SANDBOX_API_KEY`
(for instance in a `.env` the scripts read): `init` makes it the `admin` key, and `sandboxctl key DIR sync`
makes `admin` follow it again after you change it. In the same way `ANTHROPIC_API_KEY` / `OPENAI_API_KEY` in
the environment are used, without asking, when you choose "API key" as the login of Claude Code / Codex.

A request carries the key as `Authorization: Bearer <key>` or `X-API-Key: <key>`. nginx checks it against
`nginx/keys/api_keys.map`; the gateway inside the sandbox checks it again against SHA-256 digests
(`secrets/gateway/api_keys`), so the agents working in the sandbox cannot read the keys that open it, and the
gateway stays closed even if it is reached without the proxy. Only `/healthz` answers without a key.
