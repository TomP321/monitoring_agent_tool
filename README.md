# pcctl

[![CI](https://github.com/TomP321/pcctl/actions/workflows/ci.yml/badge.svg)](https://github.com/TomP321/pcctl/actions/workflows/ci.yml) [![Release](https://img.shields.io/github/v/release/TomP321/pcctl)](https://github.com/TomP321/pcctl/releases/latest) [![Docker pulls](https://img.shields.io/docker/pulls/tomp32/agent-sandbox)](https://hub.docker.com/r/tomp32/agent-sandbox) [![License](https://img.shields.io/badge/license-Apache--2.0-blue)](LICENSE)

Lets AI coding agents (Claude Code, Codex, any MCP client) use a GNOME/Wayland desktop: screenshots, mouse and
keyboard, windows, clipboard, CPU and GPU readings, and a journal of everything they do. Needs only the Python 3 of
the desktop: no pip, no Node, no root.

> [!CAUTION]
> **Linux with a GNOME desktop on Wayland only.** pcctl does not install on macOS or Windows.
> There, use the [sandbox](sandbox/README.md): it runs on Apple Silicon Macs and on x86_64, with or without an NVIDIA card.

## Install on this desktop

```
curl -fsSL https://github.com/TomP321/pcctl/releases/latest/download/install.sh | bash
```

![install.sh run again on an installed desktop: it updates the sources and checks every layer](docs/media/install.gif)

[`install.sh`](scripts/install.sh) gets the sources into `~/.local/share/pcctl` and runs `pcctl ensure`; run it again to update.
`pcctl uninstall` takes it out again.

The GIFs below are real runs on a GNOME desktop, filmed with `pcctl record`. Output that named the author's own
windows, processes or home folder is left out.

### Check the installation

```
pcctl doctor                              # health of every layer
```

![pcctl doctor](docs/media/doctor.gif)

```
pcctl selftest                            # 18 live checks (takes the mouse for about 10 s)
```

![pcctl selftest: a test window takes the monitor, then the 18 checks pass](docs/media/selftest.gif)

### See and act

```
pcctl screenshot -o /tmp/s.png            # see
pcctl click 1200 640                      # act: also move, drag, scroll, key ctrl+s, type 'text' --enter
```

![pcctl clicks into nano, types a line and saves it with ctrl+s](docs/media/input.gif)

```
pcctl windows                             # windows; pcctl clipboard get
```

![pcctl windows lists, maximizes and restores a window, then sets and reads the clipboard](docs/media/windows.gif)

### Hardware and screen

```
pcctl perf --watch                        # CPU, RAM, GPU, temperatures
```

![pcctl perf --watch while a CPU load starts and stops](docs/media/perf.gif)

```
pcctl record start -t 30 --mp4            # film a monitor; pcctl record stop
```

![This GIF is the recording itself: pcctl record start, then pcctl record stop](docs/media/record.gif)

### Watch the agents

Codex writes and tests a small program on the right; on the left pcctl follows it.

```
pcctl agents -w                           # which agents are running, and on what
```

![pcctl agents -w while Codex works](docs/media/agents.gif)

```
pcctl panel                               # the same in a window
```

![The panel while Codex works: load, agents and their activity](docs/media/panel.gif)

```
pcctl log -f                              # what agents are doing, live; pcctl log --summary --since 7d
```

![pcctl log -f while Codex works](docs/media/log.gif)

Agents get the same features as the MCP server `pc`. `pcctl --help` lists everything.

## The sandbox

The same as a Docker machine for agents, with its own commands ([sandbox/](sandbox/README.md)):

```
curl -fsSLO https://github.com/TomP321/pcctl/releases/latest/download/sandboxctl
curl -fsSLO https://github.com/TomP321/pcctl/releases/latest/download/setup.sh
curl -fsSLO https://github.com/TomP321/pcctl/releases/latest/download/deploy.sh
python3 sandboxctl init ~/sandbox --local                  # this computer: Apple Silicon or x86_64; --cuda with an NVIDIA card
bash setup.sh root@VPS                                    # prepare a VPS once
bash deploy.sh riskapp@VPS      # first run creates .env; fill it on the VPS, then repeat
```

On a VPS, prepare the host as root once, then deploy as `riskapp`. Its UID/GID 10001 matches the containers’
`agent` user so the deployment files are owned by the host user.

How its two default agents, Claude Code with Opus 5.5 and Codex with GPT-6.2 Sol, do on ten real jobs (time,
cost, quality, and each job sped up): [benchmark/](benchmark/README.md).

## Architecture

The sandbox, from a client's request to the containers that do the work. Thick border: the four services that
`deploy.sh` or `sandboxctl start` runs, always on.

```mermaid
flowchart TD
    client["MCP client<br>Claude Code, Codex, Claude Desktop"]
    proxy["proxy<br>HTTPS, API key"]
    gateway["sandbox<br>MCP gateway"]
    launcher["launcher<br>talks to Docker"]

    subgraph demand["Created on demand, removed when idle"]
        sessionA["session A<br>shell, files, desktop"]
        sessionB["session B<br>shell, files, desktop"]
        task["task<br>Claude Code or Codex"]
    end

    monitor["monitor<br>read-only copy"]
    disk[("records/, sessions/<br>on the host")]

    client -- "POST /mcp + API key" --> proxy
    proxy --> gateway
    gateway -- "asks for a container" --> launcher
    launcher -- "creates, removes" --> demand
    gateway -- "calls of each session" --> demand
    demand -. "journal, video, usage" .-> monitor
    monitor --> disk

    classDef service stroke-width:3px
    class proxy,gateway,launcher,monitor service
```

What happens:

1. `deploy.sh` (or `sandboxctl start`) starts only the four services above; no session exists yet.
2. A client calls `https://SERVER_NAME/mcp` with its API key. The proxy checks the key and passes the request to
   the gateway, which gives the client a session (`Mcp-Session-Id`). A client that sends no session id shares one
   with the other requests of the same key and address. `initialize` and `tools/list` need no container.
3. At the session's first `shell`, `files` or desktop call the gateway asks the launcher for a container: the same
   image, with its own home, network, desktop and the agents' logins. That call and every later one of the
   session go there, one at a time. Two clients work in two containers and do not see each other's files.
4. `task` stays in the gateway: the launcher starts a container for the job, where Claude Code or Codex works;
   it is removed 5 minutes after the agent answered, and `reply` starts a new one on the same home.
5. A session's container is removed when the client ends the session or after 30 minutes without calls. If it
   vanished, the next call recreates it and is retried once.
6. At most 6 sessions and 6 tasks at a time (`SANDBOX_MAX_SESSIONS`, `SANDBOX_MAX_WORKERS`): at the limit the one
   idle the longest makes room; one that is working never does.
7. The monitor reads every container's home read-only and copies the journal, the programs started, usage,
   tokens and video to `records/`, and each session's transcript and files to `sessions/<id>/` on the host,
   where the agents cannot reach.

Details: [the services](sandbox/docs/README.md#what-it-is), [containers](sandbox/docs/clients/README.md#one-container-per-session-and-per-task),
[the record](sandbox/docs/monitoring/README.md), [gateway](pcctl/gateway/README.md), [launcher](sandbox/image/lib/sandboxd/launcher/README.md).

## How it works

| | |
|---|---|
| The sandbox's architecture: services, one container per session and per task | [above](#architecture) |
| The desktop's architecture: daemon, Mutter, PipeWire, extension | [docs](docs/README.md#how-it-works), [`pcctl/daemon/README.md`](pcctl/daemon/README.md), [`pcctl/desktop/README.md`](pcctl/desktop/README.md) |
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
| Benchmark: the default models on ten real jobs, time, cost, quality | [benchmark/](benchmark/README.md) |
| Security: what is protected and what is not | [SECURITY.md](SECURITY.md) |
| Contributing, releases, changes | [CONTRIBUTING.md](CONTRIBUTING.md), [CHANGELOG.md](CHANGELOG.md) |

License: [Apache-2.0](LICENSE).
