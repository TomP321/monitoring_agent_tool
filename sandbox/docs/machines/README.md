# The three versions

[Quick start](../../README.md) · [guides](../README.md)

| | MacBook with Apple Silicon | x86_64 | x86_64 with an NVIDIA card |
|---|---|---|---|
| Needs | Docker Desktop | Docker | Docker, NVIDIA driver, NVIDIA Container Toolkit |
| Create | `init DIR --local` | `init DIR --local` | `init DIR --local --cuda` |
| Image | `tomp32/agent-sandbox:cpu` (ARM64), 3.0 GB | `:cpu`, 3.5 GB | `:cuda`, 8 GB |
| With `--headless` | `:cpu-headless`, 2.8 GB | `:cpu-headless`, 3.3 GB | `:cuda-headless`, 7.9 GB |
| Desktop and 3D drawn by | the CPU | the CPU | the card |
| Blender | 5.0 (Ubuntu's: blender.org has no Linux ARM64 build) | 5.3 | 5.3 |
| CUDA toolkit, cuDNN | no | no | yes (13.2) |

`init` without `--image` picks the image from these options, in the release of the `sandboxctl` you run
(`tomp32/agent-sandbox:1.7.0-cpu`, ...: a release's images never change); Docker pulls the right
architecture by itself. The tags without a version (`cpu`, `cuda`, ...) follow the latest release.

## MacBook with Apple Silicon

- Docker Desktop > Settings > Resources: 8 GB of memory or more. `init` sizes the containers on what Docker has.
- `python3` comes with `xcode-select --install`. Port 443 refused: add `--https-port 8443`.
- Docker on macOS does not give containers the Mac's GPU (no Metal): drawing and video encoding are on the CPU.
- Claude Desktop: see [clients](../clients/README.md#claude-desktop).

## x86_64 with an NVIDIA card

- `docker info` must list the `nvidia` runtime or the CDI device `nvidia.com/gpu=all`; `init --cuda` uses
  whichever is there, for the sandbox and for the containers of sessions and tasks.
- The card does Cycles (OptiX/CUDA), CUDA programs and video encoding (NVENC).
- The host's driver must support the image's CUDA version (`nvidia-smi` prints it as "CUDA Version").
- `--gpu` alone gives the card to the `:cpu` image: Blender and NVENC use it, the CUDA toolkit is not there.

## Without a graphics card

Modelling, import and export take the same time. Looking at a model is fine (solid shading in under a second).
Rendering is the cost: against a mid-range NVIDIA card, EEVEE on the CPU is about 60 times slower, Cycles about 14.

## Headless

No GNOME, no screen, no video: agents work in the shell (`blender -b`, `freecadcmd`, `soffice --headless`,
`firefox --headless`). The MCP tools are `perf`, `shell`, `files`, `task`, `log`, `agents`. In place of the screen
video every task is recorded as a terminal session (`terminal/<task>.cast`, `.txt`, `.html` in its session folder).
Everything else is the same. Source: `DESKTOP` in the [`Dockerfile`](../../Dockerfile), [`sandbox-session`](../../image/bin/sandbox-session).
