# Agent sandbox

A Docker machine where Claude Code and Codex work freely and everything they do is recorded outside their reach.
Needs Docker and Python 3.

```
curl -fsSLO https://raw.githubusercontent.com/TomP321/monitoring_agent_tool/main/sandbox/sandboxctl
curl -fsSLO https://raw.githubusercontent.com/TomP321/monitoring_agent_tool/main/sandbox/deploy.sh     # only for a VPS
```

Create it, in the version for your machine ([details](docs/machines/README.md)):

| Machine | Command |
|---|---|
| MacBook with Apple Silicon | `python3 sandboxctl init ~/sandbox --local` |
| x86_64 | `python3 sandboxctl init ~/sandbox --local` |
| x86_64 with an NVIDIA card (CUDA) | `python3 sandboxctl init ~/sandbox --local --cuda` |
| VPS without a graphics card | `bash deploy.sh root@VPS --domain sandbox.example.org --email you@example.org` ([deploy.sh](deploy.sh)) |

Add `--headless` to any of them for the version without the desktop. Then:

```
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

## How it works

| | |
|---|---|
| The parts | [docs](docs/README.md#what-it-is) |
| The three versions, headless | [docs/machines](docs/machines/README.md), [`Dockerfile`](Dockerfile) |
| What is recorded, and why agents cannot alter it | [docs/monitoring](docs/monitoring/README.md), [`sandbox-monitor`](image/bin/sandbox-monitor) |
| One folder per session | [docs/monitoring](docs/monitoring/README.md#one-folder-per-session) |
| One container per session and per task | [docs/clients](docs/clients/README.md#one-container-per-session-and-per-task), [`sandbox-launcher`](image/bin/sandbox-launcher) |
| MCP tools, jobs with `task`, files, Claude Desktop | [docs/clients](docs/clients/README.md) |
| As an MCP tool from the Anthropic or OpenAI API | [docs/clients](docs/clients/README.md#from-the-anthropic-or-openai-api) |
| Domains, accounts, models, API keys | [docs/deploy](docs/deploy/README.md), [`sandboxctl`](sandboxctl) |
| The ten test jobs | [docs/tests](docs/tests/README.md) |
| What gets into the image, building it | [docs/build](docs/build/README.md#what-gets-into-the-image-and-what-cannot) |
