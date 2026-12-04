# pcctl

[![CI](https://github.com/TomP321/monitoring_agent_tool/actions/workflows/ci.yml/badge.svg)](https://github.com/TomP321/monitoring_agent_tool/actions/workflows/ci.yml) [![Release](https://img.shields.io/github/v/release/TomP321/monitoring_agent_tool)](https://github.com/TomP321/monitoring_agent_tool/releases/latest) [![Docker pulls](https://img.shields.io/docker/pulls/tomp32/agent-sandbox)](https://hub.docker.com/r/tomp32/agent-sandbox) [![License](https://img.shields.io/badge/license-Apache--2.0-blue)](LICENSE)

Eyes, hands and hardware awareness for AI coding agents (Claude Code, Codex, any MCP client) on a GNOME/Wayland
desktop, with a journal of everything they do. Needs only the Python 3 of the desktop: no pip, no Node, no root.

> [!CAUTION]
> **Linux with a GNOME desktop on Wayland only.** pcctl does not install on macOS or Windows.
> There, use the [sandbox](sandbox/README.md): it runs on Apple Silicon Macs and on x86_64, with or without an NVIDIA card.

## Install on this desktop

```
curl -fsSL https://github.com/TomP321/monitoring_agent_tool/releases/latest/download/install.sh | bash
```

[`install.sh`](scripts/install.sh) gets the sources into `~/.local/share/pcctl` and runs `pcctl ensure`; run it again to update.
`pcctl uninstall` takes it out again.

```
pcctl doctor                              # health of every layer
pcctl selftest                            # 18 live checks (takes the mouse for about 10 s)

pcctl screenshot -o /tmp/s.png            # see
pcctl click 1200 640                      # act: also move, drag, scroll, key ctrl+s, type 'text' --enter
pcctl windows                             # windows; pcctl clipboard get
pcctl perf --watch                        # CPU, RAM, GPU, temperatures
pcctl record start -t 30 --mp4            # film a monitor; pcctl record stop

pcctl agents -w                           # which agents are running, and on what
pcctl panel                               # the same in a window
pcctl log -f                              # what agents are doing, live; pcctl log --summary --since 7d
```

Agents get the same features as the MCP server `pc`. `pcctl --help` lists everything.

## The sandbox

The same as a Docker machine for agents, with its own commands ([sandbox/](sandbox/README.md)):

```
curl -fsSLO https://github.com/TomP321/monitoring_agent_tool/releases/latest/download/sandboxctl
curl -fsSLO https://github.com/TomP321/monitoring_agent_tool/releases/latest/download/setup.sh
curl -fsSLO https://github.com/TomP321/monitoring_agent_tool/releases/latest/download/deploy.sh
python3 sandboxctl init ~/sandbox --local                  # this computer: Apple Silicon or x86_64; --cuda with an NVIDIA card
bash setup.sh root@VPS                                    # prepare a VPS once
bash deploy.sh riskapp@VPS --domain sandbox.example.org --email you@example.org      # a VPS without a graphics card
```

On a VPS, prepare the host as root once, then deploy as `riskapp`. Its UID/GID 10001 matches the containers’
`agent` user so the deployment files are owned by the host user.

## How it works

| | |
|---|---|
| Architecture: daemon, Mutter, PipeWire, extension | [docs](docs/README.md#how-it-works), [`pcctl/daemon/README.md`](pcctl/daemon/README.md), [`pcctl/desktop/README.md`](pcctl/desktop/README.md) |
| The agents' monitor | [docs](docs/README.md#the-agents-monitor) |
| The "agent at work" band | [docs](docs/README.md#the-band), [`pcctl/overlay/README.md`](pcctl/overlay/README.md), [extension](docs/specs/extension.md) |
| Screen recording | [docs](docs/README.md#screen-recording), [`pcctl/recorder/README.md`](pcctl/recorder/README.md) |
| Activity journal | [docs](docs/README.md#activity-journal), [`pcctl/journal/README.md`](pcctl/journal/README.md), [`pcctl/activity.py`](pcctl/activity.py) |
| Agents and the panel | [docs](docs/README.md#agents-and-the-panel), [`pcctl/agents/README.md`](pcctl/agents/README.md), [panel](docs/specs/panel.md) |
| Performance notes to agents | [`pcctl/perf/README.md`](pcctl/perf/README.md), [spec](docs/specs/perf.md) |
| What `ensure` installs, and where | [docs](docs/README.md#persistence), [`pcctl/ensure/README.md`](pcctl/ensure/README.md) |
| Settings, logs, uninstall, tests | [docs](docs/README.md#settings), [`pcctl/configuration.py`](pcctl/configuration.py) |
| MCP server (stdio and HTTP) | [`pcctl/mcp/README.md`](pcctl/mcp/README.md), [`pcctl/gateway/README.md`](pcctl/gateway/README.md) |
| The Docker sandbox | [sandbox/](sandbox/README.md) |
| Security: what is protected and what is not | [SECURITY.md](SECURITY.md) |
| Contributing, releases, changes | [CONTRIBUTING.md](CONTRIBUTING.md), [CHANGELOG.md](CHANGELOG.md) |

License: [Apache-2.0](LICENSE).
