# The agents' machine as a Docker image: the guides

The commands to create, start, stop, connect and test a sandbox are in the [quick start](../README.md). These
pages hold everything else.

| Guide | What is in it |
|---|---|
| [deploy/](deploy/README.md) | `sandboxctl init` in full: on a public domain with Let's Encrypt, the files it writes, accounts and models, API keys |
| [clients/](clients/README.md) | reaching it over MCP: the tools, `task` (messages and files in, answers and files out), one container per session and per task, file transfer |
| [monitoring/](monitoring/README.md) | the record kept outside the agents' reach: journal, program starts, video, usage and tokens, subscription limits, one folder per session |
| [tests/](tests/README.md) | `sandboxctl test` in full: the ten jobs, what is checked, options |
| [images/](images/README.md) | the four images, without a graphics card, without a desktop (headless), what is inside |
| [mac/](mac/README.md) | on a Mac with Apple Silicon, Claude Desktop |
| [build/](build/README.md) | building and publishing the images, what can and cannot get into them |

## What it is

`sandbox/` turns what makes this workstation usable by AI agents into an image that runs on any Docker host,
with or without a graphics card:

- a **GNOME desktop** (Wayland) with one virtual monitor, started headless: no screen, no systemd, no GPU needed;
- **pcctl** on top of it, exactly as on the workstation: screenshots, mouse and keyboard, windows, clipboard,
  screen recording, hardware telemetry, the activity journal of everything agents do;
- **Claude Code** and **Codex**, registered with pcctl's MCP server and hooks, attached to an account when the
  container is created;
- the **3D tools**: Blender, FreeCAD, OpenSCAD, f3d; plus Firefox, a terminal, a file manager, developer tools;
- an **MCP gateway** over HTTP, so that an agent elsewhere can see and drive the machine, run commands on it,
  read its journal and fetch its files;
- a **reverse proxy** (`jonasal/nginx-certbot`) in front: TLS from Let's Encrypt, access by API key;
- a **monitor**: a second container that keeps, out of the agents' reach, the journal, every program started
  and a continuous recording of the screen;
- **conda** (Miniforge) to make environments when a job needs one, and, in the `:cuda` image, NVIDIA's CUDA
  toolkit and cuDNN.

There are also **headless images** (`:cpu-headless`, `:cuda-headless`) without the desktop: same agents, tools,
gateway and monitor, no GNOME, no screen and no video. See [Without a desktop](images/README.md#without-a-desktop-the-headless-images).
`:cpu` and `:cpu-headless` run on **Apple Silicon Macs** too (they are built for x86-64 and ARM64): see
[On a Mac](mac/README.md).

The idea: inside, an agent is free to do whatever the work takes (it is root in its container if it wants);
what it does is always written down and filmed, and the record is kept where it cannot change it. Without
that a sandbox is just a box.

```
agent elsewhere ── HTTPS, API key ──► nginx-certbot ──► MCP gateway ─┐   (container "sandbox", user "agent")
(Claude Code, Codex, any MCP client)   (container "proxy")          │
                                                                     ├─ pcctld ── Mutter RemoteDesktop/ScreenCast
docker exec ── sandbox-run ── claude / codex ── pcctl mcp (stdio) ───┘            GNOME Shell --headless
                                                                                  PipeWire · Mesa (llvmpipe) or GPU
```
