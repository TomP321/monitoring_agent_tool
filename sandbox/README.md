# Agent sandbox

A Docker machine where Claude Code and Codex work freely, while everything they do is recorded outside their
reach. This page: the commands you need, in order. Everything else: [docs/](docs/README.md).

## 1. Get it

You need Docker (running) and Python 3. Then download one file:

```
curl -fsSLO https://raw.githubusercontent.com/TomP321/monitoring_agent_tool/main/sandbox/sandboxctl
```

## 2. Create

On your computer (Linux, or a Mac with Apple Silicon), reachable at `https://localhost`:

```
python3 sandboxctl init ~/sandbox --local
```

It asks how Claude Code and Codex log in (subscription or API key) and whether to start: answer yes.
Without a desktop: add `--image tomp32/agent-sandbox:cpu-headless`.

On a VPS without a graphics card (Ubuntu or Debian), from your computer; it installs Docker too:

```
curl -fsSLO https://raw.githubusercontent.com/TomP321/monitoring_agent_tool/main/sandbox/deploy.sh
bash deploy.sh root@YOUR-VPS --domain sandbox.example.org --email you@example.org
```

No domain: leave `--domain` and `--email` out. Without a desktop: add `--headless`.

## 3. Stop, start, status

```
python3 sandboxctl stop ~/sandbox        # files, logins, keys and records are kept
python3 sandboxctl start ~/sandbox
python3 sandboxctl status ~/sandbox
```

## 4. Keys

| Key | For | Where |
|---|---|---|
| the sandbox's key, `sbx_...` | your client talks to the sandbox | made by `init`; shown by `python3 sandboxctl key ~/sandbox list --show`; goes into your client (step 5) |
| an Anthropic / OpenAI key, `sk-...` | the agents inside work without a subscription | `python3 sandboxctl login ~/sandbox` asks for it and stores it in `~/sandbox/secrets/accounts.env` |

## 5. Connect your client

```
python3 sandboxctl connect ~/sandbox --show
```

Prints the lines to paste for Claude Code, Codex and Claude Desktop, with address and key filled in.

## 6. Test

```
python3 sandboxctl test ~/sandbox --quick                                        # 10 seconds, no tokens
python3 sandboxctl test ~/sandbox                                                # ten real jobs for the agent inside
python3 sandboxctl test ~/sandbox --agent claude --model claude-sonnet-5-5       # choose agent and model
python3 sandboxctl test ~/sandbox --agent codex --model gpt-6.2-sol
```

Each line ends with `ok` or `FAIL`. `--only 1,9` runs some jobs, `-j 3` three at a time, `--list` shows them.
The ten jobs use the agent's account (10 to 40 minutes, depending on the model).

## Everything else

| | |
|---|---|
| [docs/deploy](docs/deploy/README.md) | servers and domains, accounts, models, API keys |
| [docs/clients](docs/clients/README.md) | the MCP tools, giving jobs with `task`, files |
| [docs/monitoring](docs/monitoring/README.md) | the record: journal, video, usage, tokens, one folder per session |
| [docs/tests](docs/tests/README.md) | the ten jobs, what is checked, troubleshooting |
| [docs/images](docs/images/README.md) | the four images, graphics cards, headless |
| [docs/mac](docs/mac/README.md) | Mac with Apple Silicon, Claude Desktop |
| [docs/build](docs/build/README.md) | building the images yourself |
