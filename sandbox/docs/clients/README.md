# Using it from a client

[Quick start](../../README.md) · [guides](../README.md)

`sandboxctl connect DIR --show` prints these with the address and the key filled in.

```
claude mcp add --transport http sandbox https://HOST/mcp --header "Authorization: Bearer KEY"
codex mcp add sandbox --url https://HOST/mcp --bearer-token-env-var SANDBOX_API_KEY
```

A `--local` sandbox has its own CA: `NODE_EXTRA_CA_CERTS=DIR/local-ca.pem claude`, `SSL_CERT_FILE=DIR/local-ca-bundle.pem codex`.
For `codex exec` add `default_tools_approval_mode = "approve"` under `[mcp_servers.sandbox]` in `~/.codex/config.toml`.

## Claude Desktop

Its custom connectors start from Anthropic's cloud and cannot see `localhost` or a private network, and they do
not send an API key. Use its configuration file instead (Settings > Developer > Edit Config), with Node.js
installed, then restart the app:

```json
{"mcpServers": {"sandbox": {
  "command": "/opt/homebrew/bin/npx",
  "args": ["-y", "mcp-remote@0.16.6", "https://localhost/mcp", "--header", "Authorization:${SANDBOX_AUTH}"],
  "env": {"SANDBOX_AUTH": "Bearer KEY", "NODE_EXTRA_CA_CERTS": "/Users/YOU/sandbox/local-ca.pem"}}}}
```

`command` is the full path of `npx` (`which npx`). `NODE_EXTRA_CA_CERTS` only for a `--local` sandbox.

## From the Anthropic or OpenAI API

Both APIs call the sandbox from their own cloud: it must be on a public domain with a Let's Encrypt certificate
(set `SERVER_NAME` and `CERTBOT_EMAIL` in the deployment’s `.env`), not `--local` and not an IP address with a local CA. `KEY` is the sandbox's key.

```python
import anthropic  # Messages API, MCP connector (beta)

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

from openai import OpenAI  # Responses API, remote MCP tool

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

## The tools

| Tool | |
|---|---|
| `screenshot` `click` `move` `drag` `scroll` `type` `key` `actions` `clipboard` `windows` `record` | the desktop (not in headless images) |
| `perf` | CPU, memory, GPU, temperatures |
| `shell` | run a command; `background:true` for GUI programs and long jobs |
| `files` | read, write, list files (up to 8 MB inside a result) |
| `log`, `agents` | the activity journal; which agents are running |
| `task` | give a job to the sandbox's own Claude Code or Codex |

```
task action=start agent=claude model=claude-sonnet-5-5 message="..." files=[{name, content}] wait_s=600
task action=result id=t-...        # a job still running after wait_s keeps running: ask again
task action=reply  id=t-... message="..."
task action=list
```

The agent finds the files in `in/` and leaves its own in `out/`: they come back in the answer (up to 8 MB each,
24 MB in all; larger ones as links). Source: [`tasks/`](../../../pcctl/tasks/README.md), [`gateway/`](../../../pcctl/gateway/README.md).

## One container per session and per task

- Every MCP session gets its own container at its first `shell`, `files` or desktop call. It is removed when the
  client ends the session or after 30 minutes without calls.
- Every task gets its own container: its own desktop, home, task folder and network (the internet, not the other
  containers). It is removed 5 minutes after the agent answered; `reply` starts a new one on the same home.
- At the limit (`SANDBOX_MAX_WORKERS`, `SANDBOX_MAX_SESSIONS`) the one idle the longest makes room; one that is
  working never does.

Source: [`sandbox-launcher`](../../image/bin/sandbox-launcher).

## Files over HTTP

```
GET /files/home/<path below /home/agent>      PUT /files/home/<path>      GET /files/home/<folder>/   (listing)
GET /s/<session id>/files/home/<path>         the same in a session's container
```
