# Agent sandbox

A Docker machine where Claude Code and Codex work freely and everything they do is recorded outside their reach.
Needs Docker and Python 3.

```
curl -fsSLO https://raw.githubusercontent.com/TomP321/monitoring_agent_tool/main/sandbox/sandboxctl

python3 sandboxctl init ~/sandbox --local       # create (asks the agents' logins, then starts it)
python3 sandboxctl stop ~/sandbox               # switch off (data is kept)
python3 sandboxctl start ~/sandbox              # switch on
python3 sandboxctl status ~/sandbox

python3 sandboxctl key ~/sandbox list --show    # the sandbox's API key
python3 sandboxctl connect ~/sandbox --show     # where that key goes: the lines for Claude Code, Codex, Claude Desktop
python3 sandboxctl login ~/sandbox              # the agents' own accounts (subscription or Anthropic / OpenAI key)

python3 sandboxctl test ~/sandbox --quick       # is it working? 10 seconds, no tokens
python3 sandboxctl test ~/sandbox --agent claude --model claude-sonnet-5-5    # ten real jobs
python3 sandboxctl test ~/sandbox --agent codex --model gpt-6.2-sol
```

On a VPS without a graphics card, from your computer:

```
curl -fsSLO https://raw.githubusercontent.com/TomP321/monitoring_agent_tool/main/sandbox/deploy.sh
bash deploy.sh root@YOUR-VPS --domain sandbox.example.org --email you@example.org
```

Without the desktop: `--image tomp32/agent-sandbox:cpu-headless` for `init`, `--headless` for `deploy.sh`.

## How it works

| | |
|---|---|
| What it is, the parts | [docs/README.md](docs/README.md#what-it-is) |
| What is recorded, and why agents cannot alter it | [docs/monitoring](docs/monitoring/README.md), [`sandbox-monitor`](image/bin/sandbox-monitor) |
| One folder per session | [docs/monitoring](docs/monitoring/README.md#one-folder-per-session) |
| One container per session and per task | [docs/clients](docs/clients/README.md#one-container-per-session-and-per-task), [`sandbox-launcher`](image/bin/sandbox-launcher) |
| MCP tools, jobs with `task`, files | [docs/clients](docs/clients/README.md) |
| Domains, accounts, models, API keys | [docs/deploy](docs/deploy/README.md), [`sandboxctl`](sandboxctl), [`deploy.sh`](deploy.sh) |
| The ten test jobs | [docs/tests](docs/tests/README.md) |
| The images: GPU, headless, what is inside | [docs/images](docs/images/README.md), [`sandbox-session`](image/bin/sandbox-session) |
| Mac with Apple Silicon, Claude Desktop | [docs/mac](docs/mac/README.md) |
| What gets into the image, building it | [docs/build](docs/build/README.md#what-gets-into-the-image-and-what-cannot), [`Dockerfile`](Dockerfile) |
