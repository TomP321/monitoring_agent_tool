# Agent sandbox

[![CI](https://github.com/TomP321/monitoring_agent_tool/actions/workflows/ci.yml/badge.svg)](https://github.com/TomP321/monitoring_agent_tool/actions/workflows/ci.yml) [![Release](https://img.shields.io/github/v/release/TomP321/monitoring_agent_tool)](https://github.com/TomP321/monitoring_agent_tool/releases/latest) [![Docker pulls](https://img.shields.io/docker/pulls/tomp32/agent-sandbox)](https://hub.docker.com/r/tomp32/agent-sandbox) [![License](https://img.shields.io/badge/license-Apache--2.0-blue)](../LICENSE)

A Docker machine where Claude Code and Codex work freely and everything they do is recorded outside their reach.
Needs Docker and Python 3.

```
curl -fsSLO https://github.com/TomP321/monitoring_agent_tool/releases/latest/download/sandboxctl
curl -fsSLO https://github.com/TomP321/monitoring_agent_tool/releases/latest/download/setup.sh     # only for a VPS
curl -fsSLO https://github.com/TomP321/monitoring_agent_tool/releases/latest/download/deploy.sh     # only for a VPS
```

For a VPS, first run `bash setup.sh root@VPS` once to prepare the host, then deploy as `riskapp`.
The host user and group `riskapp` and the image user and group `agent` share UID/GID 10001, so the host user
can manage files written by the containers. Local desktop installations can continue to use their own user.

Create it, in the version for your machine ([details](docs/machines/README.md)):

| Machine | Command |
|---|---|
| MacBook with Apple Silicon | `python3 sandboxctl init ~/sandbox --local` |
| x86_64 | `python3 sandboxctl init ~/sandbox --local` |
| x86_64 with an NVIDIA card (CUDA) | `python3 sandboxctl init ~/sandbox --local --cuda` |
| VPS without a graphics card | `bash deploy.sh riskapp@VPS` (fill `~/sandbox/.env` after first run, then repeat; [deploy.sh](../scripts/deploy.sh)) |

Add `--headless` to the local init commands, or select the headless `SANDBOX_IMAGE` in the VPS deployment’s `.env`, for the version without the desktop. Then:

```
python3 sandboxctl stop ~/sandbox               # switch off (data is kept)
python3 sandboxctl start ~/sandbox              # switch on
python3 sandboxctl status ~/sandbox
python3 sandboxctl logs ~/sandbox               # what the containers say
python3 sandboxctl upgrade ~/sandbox            # move it to this sandboxctl's release (data is kept)
python3 sandboxctl remove ~/sandbox             # delete it for good

python3 sandboxctl key ~/sandbox list --show    # the sandbox's API key
python3 sandboxctl connect ~/sandbox --show     # where that key goes: the lines for Claude Code, Codex, Claude Desktop
python3 sandboxctl login ~/sandbox              # the agents' own accounts (subscription or Anthropic / OpenAI key)

python3 sandboxctl test ~/sandbox --quick       # is it working? 10 seconds, no tokens
python3 sandboxctl test ~/sandbox --agent claude --model claude-sonnet-5-5    # ten real jobs
python3 sandboxctl test ~/sandbox --agent codex --model gpt-6.2-sol
```

## Integration

`python3 sandboxctl connect ~/sandbox --show` prints these with your address and key. `KEY` is the sandbox's key.

**Claude Code**

```
claude mcp add --transport http sandbox https://localhost/mcp --header "Authorization: Bearer KEY"
NODE_EXTRA_CA_CERTS=~/sandbox/local-ca.pem claude          # the variable only for a --local sandbox
```

**Claude Desktop**: Settings > Developer > Edit Config, then restart the app (needs Node.js; `command` is the output of `which npx`):

```json
{"mcpServers": {"sandbox": {
  "command": "/opt/homebrew/bin/npx",
  "args": ["-y", "mcp-remote@0.16.6", "https://localhost/mcp", "--header", "Authorization:${SANDBOX_AUTH}"],
  "env": {"SANDBOX_AUTH": "Bearer KEY", "NODE_EXTRA_CA_CERTS": "/Users/YOU/sandbox/local-ca.pem"}}}}
```

**Anthropic API and OpenAI API**: they call the sandbox from their cloud, so it must be on a public domain
(set `SERVER_NAME` and `CERTBOT_EMAIL` in the deployment’s `.env`), not `--local`.

```python
import anthropic

r = anthropic.Anthropic().beta.messages.create(
    model="claude-opus-5-5",
    max_tokens=16000,
    betas=["mcp-client-2025-11-20", "server-side-fallback-2026-07-01"],
    fallbacks="default",
    mcp_servers=[
        {"type": "url", "name": "sandbox", "url": "https://sandbox.example.org/mcp", "authorization_token": KEY}
    ],
    tools=[{"type": "mcp_toolset", "mcp_server_name": "sandbox"}],
    messages=[{"role": "user", "content": "Run `uname -a` in the sandbox."}],
)

from openai import OpenAI

r = OpenAI().responses.create(
    model="gpt-6.2-sol",
    tools=[
        {
            "type": "mcp",
            "server_label": "sandbox",
            "server_url": "https://sandbox.example.org/mcp",
            "headers": {"Authorization": f"Bearer {KEY}"},
            "require_approval": "never",
        }
    ],
    input="Run `uname -a` in the sandbox.",
)
```

Codex, the tools and `task`: [docs/clients](docs/clients/README.md).

## How it works

| | |
|---|---|
| The parts | [docs](docs/README.md#what-it-is) |
| The three versions, headless | [docs/machines](docs/machines/README.md), [`Dockerfile`](Dockerfile) |
| What is recorded, and why agents cannot alter it | [docs/monitoring](docs/monitoring/README.md), [`sandbox-monitor`](image/bin/sandbox-monitor) |
| One folder per session | [docs/monitoring](docs/monitoring/README.md#one-folder-per-session) |
| One container per session and per task | [docs/clients](docs/clients/README.md#one-container-per-session-and-per-task), [`sandbox-launcher`](image/bin/sandbox-launcher) |
| MCP tools, jobs with `task`, files, Claude Desktop | [docs/clients](docs/clients/README.md) |
| Domains, accounts, models, API keys | [docs/deploy](docs/deploy/README.md), [`sandboxctl`](sandboxctl) |
| The ten test jobs | [docs/tests](docs/tests/README.md) |
| What gets into the image, building it | [docs/build](docs/build/README.md#what-gets-into-the-image-and-what-cannot) |
| Security: what is protected and what is not | [SECURITY.md](../SECURITY.md) |
