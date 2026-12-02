# The images

[Back to the quick start](../../README.md) · [all the guides](../README.md)

Four public images on Docker Hub, pulled without logging in:

| Tag | | Size to pull |
|---|---|---|
| `tomp32/agent-sandbox:cpu` | GNOME desktop; runs anywhere, with or without a graphics card; x86-64 and ARM64 (Apple Silicon) | about 3.5 GB |
| `tomp32/agent-sandbox:cuda` | the same plus NVIDIA's CUDA toolkit and cuDNN, for hosts with an NVIDIA card; x86-64 | about 8 GB |
| `tomp32/agent-sandbox:cpu-headless` | `:cpu` without the desktop (no GNOME, no screen, no video); x86-64 and ARM64 | about 3.3 GB |
| `tomp32/agent-sandbox:cuda-headless` | `:cuda` without the desktop; x86-64 | about 7.9 GB |

Choose one with `sandboxctl init DIR --image TAG` (the default is `:cpu`); add `--gpu` on a host with an NVIDIA
card and the NVIDIA Container Toolkit.

## Without a graphics card

GNOME Shell's headless backend needs no GPU: when the container has none, Mesa draws the desktop and every
OpenGL/Vulkan application on the CPU (llvmpipe / lavapipe). pcctl works the same; what changes is how fast 3D
applications draw. Measured on the workstation this was developed on (24 CPU threads, RTX 4070 SUPER),
Blender 5.3, a 208 000-face object, 1920×1080, the graphics card hidden from Blender for the right column:

| | with the GPU | CPU only |
|---|---|---|
| Modelling: exact boolean + subdivision + decimate | 10.3 s | 10.2 – 10.4 s |
| Export STL / glTF | 0.04 s / 0.7 s | 0.02 s / 0.6 s |
| One frame in solid shading (Workbench: what the viewport shows) | 0.17 s | 0.6 – 0.7 s |
| One frame in EEVEE (material / rendered preview) | 0.35 s | 19 – 22 s |
| Cycles, 128 samples | 1.6 s (OptiX) | 22.7 s |

What that means for an agent:

- **Creating models is not affected.** Geometry (Blender modifiers and geometry nodes, FreeCAD's OpenCASCADE
  kernel, OpenSCAD's CGAL/Manifold) is computed by the CPU either way, and so are import and export. An agent
  that builds a part with `blender -b --python`, `freecadcmd` or `openscad` gets the same file in the same time.
- **Looking at the model is slower but fine.** An agent looks through screenshots, not at 60 frames per second:
  a solid-shaded viewport redrawing in well under a second is enough. Orbiting a heavy scene by hand is the
  one thing that feels slow.
- **Rendered previews are the cost.** EEVEE on the CPU is about 60 times slower, Cycles about 14 times slower
  than on this card; with the 4 to 8 virtual CPUs of a typical cloud machine, several times slower again. Use
  solid shading or `f3d` pictures to check shape, low sample counts for a look, and keep final renders for a
  host with a GPU.
- **What does need a GPU**: generative 3D models (image/text to mesh: they need CUDA and VRAM), GPU rendering,
  sculpting on millions of polygons, hardware video encoding (recordings fall back to software encoders).

**By default a sandbox does not use the graphics card**, whatever the host has and whichever image (also
`-cuda`): no `--gpu`, no card. With `--gpu` (NVIDIA Container Toolkit on the host) the card is given to the sandbox for computing: Cycles
with OptiX/CUDA, CUDA programs, NVENC. `pcctl perf` shows the GPU line when it is there, and the first line of
the container log says what draws the screen.

## Without a desktop: the headless images

`:cpu-headless` and `:cuda-headless` are built from the same Dockerfile with `DESKTOP=0`: no GNOME Shell, no
PipeWire, no Xwayland, no terminal or file manager, no screen recording. They are for machines where agents
only need a shell (servers without a GPU, many tasks at once, smaller images and less memory per container).
Everything else is the same: Claude Code and Codex, Blender, FreeCAD, OpenSCAD, f3d, Firefox and LibreOffice
(in their batch modes: `blender -b`, `freecadcmd`, `firefox --headless`, `soffice --headless`), conda, CUDA in
the `-cuda` one, the gateway, the launcher with one container per session and per task, and the monitor.

Deploy them like the others (`sandboxctl init DIR --image tomp32/agent-sandbox:cpu-headless`); the image says
it has no desktop (`SANDBOX_DESKTOP=0` in its environment) and every part adapts:

- **the session** starts only the session bus, pcctld (journal, load, agents) and the gateway: ready in about
  a second instead of ten;
- **the MCP gateway** lists `perf`, `shell`, `files`, `task`, `log`, `agents` and tells clients that there is no
  screen; a desktop tool called anyway answers with an error that says so. Inside, the `pc` server of Claude
  Code and Codex has only `perf`, and the agents' notes (`AGENT_NOTES-headless.md`) tell them to use batch
  modes and to look at their work through rendered pictures;
- **the monitoring is the same minus the video**: the journal (prompts, commands, file changes), every
  program started, CPU/memory/GPU/disk/network usage, tokens and cost, the session folders. In place of the
  screen, **each message of each task is written as a terminal recording** (`pcctl task-view --cast`, the
  same view the desktop images show in a window): the monitor copies it out of the agent's reach and the
  session folder gets, under `terminal/`, `<task>-turnN.cast` (`asciinema play` replays it), `<task>.txt` (the
  same as plain text) and `<task>.html` (a player for the browser). `GET /monitor/status` says
  `"headless": true` instead of reporting a screen recording.

The desktop images write the same terminal recordings too, beside the screen video.

## Inside the image

| | |
|---|---|
| `sandbox-session` | PID of the session: starts and restarts session bus, PipeWire, WirePlumber, GNOME Shell, pcctld, the MCP gateway; logs to the container log and to `~/.local/state/sandbox/logs/` |
| `sandbox-accounts` | attaches the accounts, sets the agents up for unattended work, writes the notes agents read |
| `sandbox-run` | run a command inside the desktop session from `docker exec` |
| `sandbox-recorder`, `sandbox-exectrace` | the continuous screen recording and the trail of program starts |
| `sandbox-monitor` | entry point of the `monitor` container |
| `/opt/conda` | Miniforge; `conda` and `mamba` are on the PATH, `conda activate` works in every shell; environments and package cache live in `~/.conda` (the home volume) |
| `codex` | wrapper: with `SANDBOX_AUTONOMOUS=1` adds the two switches Codex has for externally sandboxed machines |
| `/usr/local/share/sandbox/AGENT_NOTES.md` | what agents are told about the machine (goes into `CLAUDE.md` / `AGENTS.md`) |

Environment of the container: `SANDBOX_RESOLUTION` (`1920x1080`), `SANDBOX_MCP_LISTEN` (`0.0.0.0:8765`, empty
to disable the gateway), `PCCTL_GATEWAY_KEYS` / `PCCTL_GATEWAY_KEY`, `TZ`. The user is `agent` (uid 1000), with
passwordless `sudo` unless the image was built with `agent_sudo: false`. Snap and Flatpak do not exist in a
container; that is why Blender, FreeCAD and Firefox come from their publishers' own packages.

`docker run --rm -p 127.0.0.1:8765:8765 -e PCCTL_GATEWAY_KEY=<24+ characters> agent-sandbox` is enough for a
local trial without the proxy.
