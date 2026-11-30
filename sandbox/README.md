# The agents' machine as a Docker image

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
- a **reverse proxy** (`jonasal/nginx-certbot`) in front: TLS from Let's Encrypt, access by API key.

```
agent elsewhere ── HTTPS, API key ──► nginx-certbot ──► MCP gateway ─┐   (container "sandbox", user "agent")
(Claude Code, Codex, any MCP client)   (container "proxy")          │
                                                                     ├─ pcctld ── Mutter RemoteDesktop/ScreenCast
docker exec ── sandbox-run ── claude / codex ── pcctl mcp (stdio) ───┘            GNOME Shell --headless
                                                                                  PipeWire · Mesa (llvmpipe) or GPU
```

## What gets into the image, and what cannot

The image is **built from a list, not copied from the disk**. `sandbox/Dockerfile` names every package and every
download; the build context is the repository, filtered by `Dockerfile.dockerignore` down to the pcctl sources
and `sandbox/image/`. Nothing in the home directory of whoever builds — applications, browser profiles, logins,
keys — is ever sent to the builder, so it cannot end up in a layer.

Two commands make that visible:

```
sandbox/sandboxctl snapshot     # versions found on this machine -> manifest.json; and the list of what stays out
sandbox/sandboxctl audit IMAGE  # looks inside a built image
```

`audit` fails when it finds: a credential file (`.credentials.json`, `auth.json`, SSH keys, keyrings, browser
cookie stores, `.netrc`, ...), a private key, a secret in the image environment, anything in a home directory,
one of the names in `manifest.json` → `never_include` (the applications that have no business there), or the
builder's user name, host name or git identity anywhere in files or in the image history. `build` runs it and
refuses to push an image that does not pass.

Accounts are attached to a **container**, never to the image (see below), and what agents store while working
lives in the `home` volume of that container.

## Build

```
sandbox/sandboxctl snapshot                       # optional: pin the versions this machine runs
sandbox/sandboxctl build -t registry.example.org/you/agent-sandbox:1 --push
```

`manifest.json` holds the versions (Ubuntu, Claude Code, Codex, Blender, FreeCAD) and the switches (`with_3d`,
`with_firefox`, `agent_sudo`). `--no-3d` builds a smaller image without the 3D applications. The engine is
`docker` (or `podman`); `SANDBOX_DOCKER="sudo docker"` when your user is not in the docker group.

## Run

On the machine that will host the sandbox (only Docker is needed there):

```
sandboxctl init ~/sandbox1 --image registry.example.org/you/agent-sandbox:1 \
                           --domain sandbox1.example.org --email you@example.org      [--gpu]
$EDITOR ~/sandbox1/secrets/accounts.env        # the Claude and OpenAI account of this sandbox
cd ~/sandbox1 && docker compose up -d
sandboxctl connect ~/sandbox1                  # the commands to register it in Claude Code / Codex
```

`init` writes a self-contained directory (copy it to the host if you prepared it elsewhere):

| File | What |
|---|---|
| `compose.yaml` | two services: `sandbox` (the image) and `proxy` (nginx-certbot); volumes `home` and `letsencrypt` |
| `compose.gpu.yaml` | added with `--gpu`: gives the sandbox the host's NVIDIA card |
| `.env` | name, image, domain, resolution of the virtual monitor, ports |
| `nginx/user_conf.d/sandbox.conf` | the HTTPS server: certificate paths, API-key check, proxy to the gateway |
| `secrets/accounts.env` | the accounts (mode 600) |
| `secrets/api_keys` | the API keys in clear, for you (mode 600); `nginx/keys/` and `secrets/gateway/` are derived from it |

Requirements for Let's Encrypt: the domain resolves to the host and ports 80 and 443 reach it. For a trial
without a public name: `--domain localhost --local-ca` (certificates from a local CA) and, if 80/443 are busy,
`--http-port 8080 --https-port 8443`.

### Accounts

Given in `secrets/accounts.env` (or as files in `/run/secrets/`), applied by `sandbox-accounts` at every start:

| Variable | Account |
|---|---|
| `CLAUDE_CODE_OAUTH_TOKEN` | a Claude subscription: the token printed by `claude setup-token` |
| `ANTHROPIC_API_KEY` | an Anthropic API key |
| `OPENAI_API_KEY` | an OpenAI API key, stored with `codex login --with-api-key` |
| `CODEX_AUTH_JSON` | a ChatGPT login: `base64 -w0 ~/.codex/auth.json`; used the first time only |
| `SANDBOX_AUTONOMOUS` | `1`: both agents act without asking for permission (the container is the boundary) |

Or log in by hand once; the home volume remembers it:

```
docker compose exec -it sandbox sandbox-run claude              # then /login
docker compose exec -it sandbox sandbox-run codex login --device-auth
```

A ChatGPT login is renewed by Codex as it is used: do not share one `auth.json` between machines that run at
the same time, log each sandbox in on its own.

### API keys

```
sandboxctl key DIR add laptop        # prints a new key; takes effect at once (the proxy is reloaded)
sandboxctl key DIR list [--show]
sandboxctl key DIR revoke laptop
```

A request carries the key as `Authorization: Bearer <key>` or `X-API-Key: <key>`. nginx checks it against
`nginx/keys/api_keys.map`; the gateway inside the sandbox checks it again against SHA-256 digests
(`secrets/gateway/api_keys`), so the agents working in the sandbox cannot read the keys that open it, and the
gateway stays closed even if it is reached without the proxy. Only `/healthz` answers without a key.

## Reaching it

```
claude mcp add --transport http sandbox1 https://sandbox1.example.org/mcp --header "Authorization: Bearer $KEY"
codex mcp add sandbox1 --url https://sandbox1.example.org/mcp --bearer-token-env-var SANDBOX_API_KEY
```

The remote MCP server offers the desktop tools of pcctl (`screenshot`, `click`, `move`, `drag`, `scroll`, `type`,
`key`, `actions`, `clipboard`, `windows`, `record`, `perf`) and four more that a remote client needs:

| Tool | |
|---|---|
| `shell` | run a command in the desktop session; `background:true` for GUI programs and long jobs |
| `files` | read / write / list files; `info` gives the download path |
| `log` | the activity journal: commands, file changes, prompts, desktop actions, per agent and per period |
| `agents` | which agents are running on the machine and what each is doing |

Files that do not fit in a tool result travel over the same door:

```
GET  /files/home/<path below /home/agent>      GET /files/root/<absolute path>     (Range supported)
PUT  /files/home/<path>                        upload
GET  /files/home/Videos/pcctl/                 a folder answers with its listing: here, the screen recordings
```

Two ways to put an agent to work, and they combine:

- **from outside**: your Claude Code or Codex uses the sandbox through MCP as its hands (its model runs on
  your account, the sandbox needs no account);
- **inside**: Claude Code / Codex run in the sandbox on the attached account, started by you
  (`docker compose exec`) or by the remote agent through `shell`, e.g.
  `claude -p "model a bracket for ... and render a preview" --output-format json` with `background:true`.

Everything either kind of agent does lands in the same journal (`pcctl log`, tool `log`), and `record` makes a
video of the screen that you can download and watch.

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

With `--gpu` (NVIDIA Container Toolkit on the host) the card is given to the sandbox for computing: Cycles
with OptiX/CUDA, CUDA programs, NVENC. `pcctl perf` shows the GPU line when it is there, and the first line of
the container log says what draws the screen.

## Inside the image

| | |
|---|---|
| `sandbox-session` | PID of the session: starts and restarts session bus, PipeWire, WirePlumber, GNOME Shell, pcctld, the MCP gateway; logs to the container log and to `~/.local/state/sandbox/logs/` |
| `sandbox-accounts` | attaches the accounts, sets the agents up for unattended work, writes the notes agents read |
| `sandbox-run` | run a command inside the desktop session from `docker exec` |
| `codex` | wrapper: with `SANDBOX_AUTONOMOUS=1` adds the two switches Codex has for externally sandboxed machines |
| `/usr/local/share/sandbox/AGENT_NOTES.md` | what agents are told about the machine (goes into `CLAUDE.md` / `AGENTS.md`) |

Environment of the container: `SANDBOX_RESOLUTION` (`1920x1080`), `SANDBOX_MCP_LISTEN` (`0.0.0.0:8765`, empty
to disable the gateway), `PCCTL_GATEWAY_KEYS` / `PCCTL_GATEWAY_KEY`, `TZ`. The user is `agent` (uid 1000), with
passwordless `sudo` unless the image was built with `agent_sudo: false`. Snap and Flatpak do not exist in a
container; that is why Blender, FreeCAD and Firefox come from their publishers' own packages.

`docker run --rm -p 127.0.0.1:8765:8765 -e PCCTL_GATEWAY_KEY=<24+ characters> agent-sandbox` is enough for a
local trial without the proxy.
