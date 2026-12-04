# Agent sandbox: guides

[Quick start](../README.md)

| Guide | |
|---|---|
| [machines](machines/README.md) | the three versions: Apple Silicon, x86_64, x86_64 with CUDA; headless |
| [deploy](deploy/README.md) | server and domain, accounts, models, API keys, limits |
| [clients](clients/README.md) | MCP tools, `task`, files, Claude Desktop |
| [monitoring](monitoring/README.md) | the record kept outside the agents' reach |
| [tests](tests/README.md) | `sandboxctl test`: the ten jobs |
| [build](build/README.md) | building and publishing the images |

## What it is

Four services, three of them from the same image:

| Service | What it does | Source |
|---|---|---|
| `sandbox` | GNOME desktop without a screen, pcctl, Claude Code, Codex, Blender, FreeCAD, Firefox, LibreOffice, conda; the MCP gateway | [`sandbox-session`](../image/lib/sandboxd/session/service.py), [`gateway/`](../../pcctl/gateway/README.md) |
| `launcher` | starts one container per MCP session and per task; the only one that talks to Docker | [`sandbox-launcher`](../image/lib/sandboxd/launcher/service.py) |
| `monitor` | copies journal, program starts, usage, tokens and video where agents cannot reach | [`sandbox-monitor`](../image/lib/sandboxd/monitor/service.py) |
| `proxy` | nginx-certbot: TLS (Let's Encrypt or a local CA), API-key check | [`nginx.conf.template`](../src/sandboxctl/templates/nginx/nginx.conf.template) |

```
client ── HTTPS, API key ──► proxy ──► gateway (sandbox) ──► launcher ──► a container per session / per task
                                └────► monitor (read-only copy of everything, on the host)
```

Inside, agents are free: no permission prompts, passwordless sudo, open internet. The protection is the
container around each session and task, and the record outside.
