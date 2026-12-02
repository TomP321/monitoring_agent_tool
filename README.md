# pcctl

Eyes, hands and hardware awareness for AI coding agents (Claude Code, Codex, any MCP client) on a GNOME/Wayland
desktop, with a journal of everything they do. Needs only the Python 3 of the desktop: no pip, no Node, no root.
The same as a Docker machine for agents: [sandbox/](sandbox/README.md).

```
git clone https://github.com/TomP321/monitoring_agent_tool ~/.local/share/pcctl
~/.local/share/pcctl/bin/pcctl ensure     # install or repair: command, daemon, Claude Code and Codex registration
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

## How it works

| | |
|---|---|
| Architecture: daemon, Mutter, PipeWire, extension | [docs](docs/README.md#how-it-works), [`pcctl/daemon.py`](pcctl/daemon.py), [`pcctl/desktop.py`](pcctl/desktop.py) |
| The agents' monitor | [docs](docs/README.md#the-agents-monitor) |
| The "agent at work" band | [docs](docs/README.md#the-band), [`pcctl/overlay.py`](pcctl/overlay.py), [extension](docs/specs/extension.md) |
| Screen recording | [docs](docs/README.md#screen-recording), [`pcctl/recorder.py`](pcctl/recorder.py) |
| Activity journal | [docs](docs/README.md#activity-journal), [`pcctl/journal.py`](pcctl/journal.py), [`pcctl/activity.py`](pcctl/activity.py) |
| Agents and the panel | [docs](docs/README.md#agents-and-the-panel), [`pcctl/agents.py`](pcctl/agents.py), [panel](docs/specs/panel.md) |
| Performance notes to agents | [`pcctl/perf.py`](pcctl/perf.py), [spec](docs/specs/perf.md) |
| What `ensure` installs, and where | [docs](docs/README.md#persistence), [`pcctl/ensure.py`](pcctl/ensure.py) |
| Settings, logs, uninstall, tests | [docs](docs/README.md#settings), [`pcctl/config.py`](pcctl/config.py) |
| MCP server (stdio and HTTP) | [`pcctl/mcp.py`](pcctl/mcp.py), [`pcctl/gateway.py`](pcctl/gateway.py) |
| The Docker sandbox | [sandbox/](sandbox/README.md) |
