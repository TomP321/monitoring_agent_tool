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
- a **reverse proxy** (`jonasal/nginx-certbot`) in front: TLS from Let's Encrypt, access by API key;
- a **monitor**: a second container that keeps, out of the agents' reach, the journal, every program started
  and a continuous recording of the screen;
- **conda** (Miniforge) to make environments when a job needs one, and, in the `:cuda` image, NVIDIA's CUDA
  toolkit and cuDNN.

There are also **headless images** (`:cpu-headless`, `:cuda-headless`) without the desktop: same agents, tools,
gateway and monitor, no GNOME, no screen and no video. See [Without a desktop](#without-a-desktop-the-headless-images).
`:cpu` and `:cpu-headless` run on **Apple Silicon Macs** too (they are built for x86-64 and ARM64): see
[On a Mac](#on-a-mac-with-apple-silicon).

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

## Free inside, on record outside

Three records are made all the time, whether or not anybody asks:

| Record | Made by | What |
|---|---|---|
| activity journal | pcctld + the agents' hooks | prompts, commands, file changes, end of turns, every screenshot, click, key press and window action, per agent |
| program starts | `sandbox-exectrace` | every program started in the container (pid, parent, user, folder, command line), including what scripts and builds spawn; from a small library loaded into each program |
| screen video | `sandbox-recorder` | the virtual monitor, continuously, in 5-minute segments (`~/Videos/pcctl/watch/`); an agent's own `record` runs beside it |
| resource use | `sandbox-usage` | every 5 s, from the container's own cgroup: CPU, memory, disk I/O, network, processes, the heaviest programs; the graphics card when there is one; the size of the home every 5 minutes |
| agents' tokens | the monitor itself | one record per model request of Claude Code and Codex, read from their session files: tokens by kind, model, session, estimated cost; Codex's plan-limit percentages |

They are written in the sandbox's home, where an agent with root could alter them. So the `monitor` container
mounts that home **read-only** and copies everything into a folder of its own on the host, `records/` next to
`compose.yaml` (the videos are plain MP4 files in `records/videos/`), within a second or two; it has no other tie to the sandbox, which can neither reach its files nor stop it. Its copy only grows:
removing or rewriting the originals does not remove what was copied, and is itself noted as an event
(`source_removed`, `source_truncated`, `video_removed_while_recording`, `video_changed_after_complete`,
`screen_recording_silent` / `resumed`). Read it through the proxy, with the same API keys, read-only:

```
GET /monitor/status                    is the screen being recorded, how fresh is each source
GET /monitor/log?since=2h&agent=claude&kinds=shell,file&grep=text&limit=200     (&format=json)
GET /monitor/exec?since=30m&grep=curl
GET /monitor/events
GET /monitor/recordings/               list; add a path to download a video (Range supported)
GET /monitor/usage?since=2h            resources over the period + the agents' tokens  (&format=json&step=60: series)
GET /monitor/usage/agents?since=1d     tokens and estimated cost per agent session  (&by=model)
```

**Subscription limits come first.** With a subscription what matters is how much of its windows is used:
Claude's 5-hour and weekly windows (and Codex's, as its plan has them). Every report starts with them, with
the latest reading, when the window resets and how much the period (or the session, in its `log/usage.txt`)
took; `GET /monitor/limits?since=1d` gives them alone (`&format=json`: every reading). They are read where
the agents report them: Claude in the stream of every `task` answer (`rate_limit_event`) and in its status
line during interactive sessions (`sandbox-limits`, written to `~/.local/state/sandbox/limits.jsonl` and copied
by the monitor), Codex in its session files. Real output, `log/usage.txt` of a session in which Claude wrote a
10-page market analysis in Word:

```
SUBSCRIPTION LIMITS (5-hour and weekly windows; latest reading, and what this period took)
  claude  5 hours  [######..............]  31.0% used, resets 17:40   (read 17:07)   this period: +3%
          week     [#######.............]  34.0% used, resets Fri 04 Dec 10:00   (read 17:07)   this period: +1%
  codex   week     [######..............]  29.0% used, resets Fri 04 Dec 09:34   (read 16:47)   this period: +0%
```

For example (a real one, from a test sandbox a few minutes after it started):

```
Sandbox usage 2026-11-30 15:21:56 -> 2026-11-30 15:24:41  (3 min, 11 samples every 3.9 s)
  CPU        avg 3.6%  max 37.5%  of 24 CPUs (avg 0.85 cores busy)
  Memory     avg 526 MB  max 670 MB  (limit 32.5 GB)
  GPU        none (graphics and rendering on the CPU)
  Disk I/O   read 5 MB, written 3 MB
  Network    received 2 MB, sent 0 MB
  Home       597 MB used, 399.9 GB free
  Processes  up to 31
  Heaviest programs (CPU time in the period, largest memory):
    pcctl                       0.5 s CPU     136 MB   /usr/bin/python3 /usr/local/bin/pcctl daemon
    gnome-shell                 0.1 s CPU     447 MB   gnome-shell --headless --wayland --virtual-monitor 1920x1080

Agents (tokens; cost estimated at API prices, see prices.json):
  agent   model                    from        to            req    input  cache rd  cache wr   output    est. $
  claude  claude-sonnet-5-5        11-30 15:24 11-30 15:24     3        6     69.4k     17.9k      298      0.08
  total: 3 requests, 87.6k tokens, about $0.08
```

Costs are what the tokens would cost at API prices (`/usr/local/share/sandbox/prices.json`, Claude models;
add OpenAI ones there, or point `SANDBOX_PRICES` of the `monitor` service at your own file). With a
subscription nothing is billed per token, but tokens are what its limits are counted in. GPU figures are the
whole card, which the sandbox may share with the host.

### One folder per session

Every MCP session of a client (Claude Code or Codex using the sandbox from outside, the test scripts, any MCP
client) gets a folder on the host, `sessions/<uuid4>/` next to `compose.yaml`, named after the session's id:

| Folder / file | What |
|---|---|
| `session.json` | client, API key name, address, start, last activity, end, calls per tool |
| `screenshot/` | every picture returned to the client, numbered by call (`0002-screenshot.png`) |
| `video/` | `screen.mp4`, the screen during the whole session (cut from the continuous recording), and the videos made with `record` |
| `input/` | what the client sent: `NNNN-task.md`, each message to an agent as markdown (agent, model, task id, the text, links to its attachments), the attachments in `NNNN-task/`, and the files of `files write` |
| `output/` | what went back: `NNNN-task.md`, each answer of an agent as markdown with links to the files it returned, those files in `NNNN-task/`, and the files of `files read` |
| `log/` | `transcript.jsonl` (every call, arguments and result), `journal.log` (the session's actions), `exec.log` (programs started meanwhile), `usage.txt` (resources and tokens) |
| `messages/` | `transcript.md`, the conversation to read with pictures inline, and one file per answer of the sandbox's agents (`0003-task-t-….md`: request and answer) |

The gateway writes the first part as the session goes; the monitor copies it out of the agents' reach and adds
`video/screen.mp4` and the files in `log/` other than the transcript two minutes after the session goes quiet (`SANDBOX_MONITOR_SESSION_QUIET_S`), the video as
soon as the 5-minute segment of the continuous recording that covers the session's end is closed. The list is
also at `GET /monitor/sessions/` (files under `/monitor/sessions/<uuid>/...`).

What this does and does not guarantee:

- What happened **before** an agent interferes is safe: it has already left the sandbox.
- An agent that is root can still **stop** being recorded from then on (kill the recorder, unload the library):
  nothing inside a container can prevent that. It cannot do it unseen: the recorder restarts by itself, a
  deleted segment is replaced within seconds, and silence shows up in `/monitor/events` and `/monitor/status`.
- Statically linked programs do not announce their own start (what they launch does). The exec trail is
  complete for ordinary programs, not a kernel audit; for that, audit on the Docker host.
- Building the image with `"agent_sudo": false` in `manifest.json` takes root away from the agents, at the
  price of `apt-get install`; they can still stop processes that run as their own user.

Settings (environment of the `sandbox` service): `SANDBOX_WATCH=0` switches the continuous recording off,
`SANDBOX_WATCH_SEGMENT_S` (300), `SANDBOX_WATCH_FPS` (12), `SANDBOX_WATCH_MAX_SIDE` (1280),
`SANDBOX_WATCH_FORMAT` (mp4), `SANDBOX_WATCH_KEEP_GB` (10), `SANDBOX_USAGE=0` switches the usage sampling
off, `SANDBOX_USAGE_INTERVAL_S` (5). So that the recordings show where the agents point, the pointer
glides to every click (`SANDBOX_POINTER_GLIDE_MS`, 300; pcctl's `pointer_glide_ms`) and is drawn at 36 px.
So that they show what an agent does when it works only in its shell, every message of a task opens a terminal
window titled "Agent · <task id>" that follows the agent live (what it says, the commands it runs and their
output, the files it writes, its answer) and closes 20 s after it finished (`SANDBOX_TASK_WINDOW`: `maximized`,
the default, `1` for a normal window, `0` for none; pcctl's `task_window`, `pcctl task-view DIR N`). The agents'
notes also ask them to open what they produce (LibreOffice, f3d, Blender, FreeCAD, Firefox) and look at it.
Of the `monitor` service:
`SANDBOX_MONITOR_KEEP_GB` (50; beyond it the oldest videos go, text records stay).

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
sandbox/sandboxctl build -t tomp32/agent-sandbox:cpu --push      # makes :cpu and :cuda
sandbox/sandboxctl build -t tomp32/agent-sandbox:cpu --flavor headless --push   # :cpu-headless and :cuda-headless
sandbox/sandboxctl build -t tomp32/agent-sandbox:cpu --only plain --flavor all \
                         --platform linux/amd64,linux/arm64 --push              # :cpu, :cpu-headless for PCs and Macs
```

`--platform` builds one image per tag for several architectures; each machine pulls its own. On an x86-64
machine ARM64 is emulated: register QEMU once (`docker run --privileged --rm tonistiigi/binfmt --install
arm64`, until the next reboot) and use Docker's containerd image store (the default since Docker 29). The
emulated build takes about 20 minutes per image on a 24-thread machine. The CUDA images stay x86-64 only.

`build` makes **two images** from the same Dockerfile and audits both (a tag ending in `:cpu` gets its pair
`:cuda`; any other tag `T` gets `T-cuda`). The public images on Docker Hub are `tomp32/agent-sandbox:cpu` and
`tomp32/agent-sandbox:cuda`, pulled without logging in:

| Tag | | Size to pull |
|---|---|---|
| `...:cpu` | runs anywhere, with or without a graphics card | about 3.5 GB |
| `...:cuda` | the same plus NVIDIA's CUDA toolkit (`nvcc`, libraries, headers) and cuDNN, for hosts with an NVIDIA card | about 8 GB |
| `...:cpu-headless` | `:cpu` without the desktop (no GNOME, no screen, no video) | about 3.3 GB |
| `...:cuda-headless` | `:cuda` without the desktop | about 7.9 GB |

The headless images are only a little smaller (Firefox, LibreOffice and Blender bring most of the graphics
libraries anyway): what they save is the desktop's processes and memory in every container, not download.
`--flavor headless` builds the two headless images (tags `T-headless` and `T-cuda-headless`, or from `:cpu`
`:cpu-headless` and `:cuda-headless`), `--flavor all` the four.

`--only plain` or `--only cuda` builds one. Both images can use a card for Blender and video encoding; the
`-cuda` one is for work that compiles or links against CUDA. **The CUDA version must not be newer than what
the hosts' drivers support** (a driver runs its own CUDA version or older; with a newer toolkit, GPU code
compiles and then silently does nothing). `nvidia-smi` prints the supported version as "CUDA Version";
`snapshot` writes this machine's into `manifest.json` (`"cuda": "13.2"`), and the sandbox warns in its log at
start when image and host do not match. When NVIDIA has no packages of that version for the image's Ubuntu
release, they are taken from its repository for an earlier release.

`manifest.json` holds the versions (Ubuntu, Claude Code, Codex, Blender, FreeCAD, Miniforge, CUDA) and the
switches (`with_3d`, `with_firefox`, `agent_sudo`). `--no-3d` builds smaller images without the 3D applications. The engine is
`docker` (or `podman`); `SANDBOX_DOCKER="sudo docker"` when your user is not in the docker group.

## Run

On the machine that will host the sandbox only Docker is needed, plus the file `sandbox/sandboxctl` (one
Python file, standard library only). Run in a terminal, `init` asks what it needs:

```
sandboxctl init ~/sandbox1 --image tomp32/agent-sandbox:cpu      # :cuda and --gpu on a host with an NVIDIA card
```

1. **where** it is reached: on this machine to try it out (`https://localhost`, see below), or on a public
   domain (asks the domain and the e-mail for Let's Encrypt);
2. **how Claude Code logs in**: Claude subscription, Anthropic API key, or none;
3. **how Codex logs in**: ChatGPT subscription, OpenAI API key, or none;
4. whether to **start** it now; if so it starts (pulling the image the first time) and does the subscription
   logins right there: Claude shows a link to open in your browser and asks for the code it gives back,
   Codex shows a link and a one-time code to enter. The logins are stored in the sandbox's home volume.

API keys are typed without being shown and go to `secrets/accounts.env` (mode 600), never into the image.
Without a terminal the same answers are given as options:

```
ANTHROPIC_API_KEY=... OPENAI_API_KEY=... \
sandboxctl init ~/sandbox1 --image tomp32/agent-sandbox:cpu --domain sandbox1.example.org --email you@example.org \
                           --claude api-key --codex api-key --start
```

Later, to change how an agent logs in, log in again, or see what the sandbox has:

```
sandboxctl login ~/sandbox1                 # asks for both agents, applies, logs in
sandboxctl login ~/sandbox1 codex           # only Codex
sandboxctl login ~/sandbox1 --status
sandboxctl connect ~/sandbox1               # the commands to register it in Claude Code / Codex
```

`init` writes a self-contained directory (copy it to the host if you prepared it elsewhere):

| File | What |
|---|---|
| `compose.yaml` | three services: `sandbox` (the image), `monitor` (the same image, keeping the record) and `proxy` (nginx-certbot); volumes `home`, `letsencrypt`, `local_ca` — every volume has a name (the image declares no `VOLUME`, so nothing gets an anonymous one) |
| `records/` | the monitor's copies: journal, program starts, usage, agents' tokens, the videos (`records/videos/`, MP4) |
| `sessions/` | one folder per MCP session, `sessions/<uuid4>/` (see above) |
| `compose.gpu.yaml` | added with `--gpu`: gives the sandbox the host's NVIDIA card |
| `.env` | name, image, domain, address and ports, resolution of the virtual monitor, how each agent logs in |
| `nginx/user_conf.d/sandbox.conf` | the HTTPS server: certificate paths, API-key check, proxy to the gateway |
| `secrets/accounts.env` | the accounts (mode 600) |
| `secrets/api_keys` | the API keys in clear, for you (mode 600); `nginx/keys/` and `secrets/gateway/` are derived from it |

Requirements for Let's Encrypt: the domain resolves to the host and ports 80 and 443 reach it.

### Trying it on this machine

`sandboxctl init ~/sandbox-test --local` (or answer "on this machine") makes the same three containers for a
test: `https://localhost`, a certificate from a local CA, the proxy listening on 127.0.0.1 only, on ports
443/80 or, when those are taken, on the first free ones from 8443/8080; no domain, e-mail or open port needed.
Its name defaults to `sandbox-local`, so it can sit beside a real one. Once it runs, `sandboxctl connect`
saves the CA as `local-ca.pem` (and `local-ca-bundle.pem`, the system's CAs plus this one) and prints how
clients trust it:

```
NODE_EXTRA_CA_CERTS=~/sandbox-test/local-ca.pem claude              # Claude Code
SSL_CERT_FILE=~/sandbox-test/local-ca-bundle.pem codex              # Codex: it needs the bundle, or loses OpenAI
curl --cacert ~/sandbox-test/local-ca.pem ...
```

Throw it away with `docker compose down -v` in its directory.

### Accounts

Chosen by `init` / `sandboxctl login`, kept in `secrets/accounts.env` (or given as files in `/run/secrets/`),
applied by `sandbox-accounts` at every start:

| Variable | Account |
|---|---|
| `CLAUDE_CODE_OAUTH_TOKEN` | a Claude subscription as a token printed by `claude setup-token` (instead of the browser login) |
| `ANTHROPIC_API_KEY` | an Anthropic API key |
| `OPENAI_API_KEY` | an OpenAI API key, stored with `codex login --with-api-key` |
| `CODEX_AUTH_JSON` | a ChatGPT login copied from elsewhere: `base64 -w0 ~/.codex/auth.json`; used the first time only |
| `SANDBOX_AUTONOMOUS` | `1`: both agents act without asking for permission (the container is the boundary) |

Models: Claude Code runs **claude-opus-5-5** and Codex **gpt-6.2-sol**, both at the model's default effort; this
is set again at every start. Other choices go in `secrets/accounts.env`: `SANDBOX_CLAUDE_MODEL`,
`SANDBOX_CLAUDE_EFFORT`, `SANDBOX_CODEX_MODEL`, `SANDBOX_CODEX_EFFORT`. A `task` can also name a model.

A ChatGPT login is renewed by Codex as it is used: do not share one `auth.json` between machines that run at
the same time, log each sandbox in on its own. The agents inside can read the login they use: give a sandbox
an account you accept to lend to the agents working in it.

### API keys

```
sandboxctl key DIR add laptop        # prints a new key; takes effect at once (the proxy is reloaded)
sandboxctl key DIR add laptop --rotate
sandboxctl key DIR list [--show]
sandboxctl key DIR revoke laptop
```

To choose the key yourself instead of having one generated, put it in the environment as `SANDBOX_API_KEY`
(for instance in a `.env` the scripts read): `init` makes it the `admin` key, and `sandboxctl key DIR sync`
makes `admin` follow it again after you change it. In the same way `ANTHROPIC_API_KEY` / `OPENAI_API_KEY` in
the environment are used, without asking, when you choose "API key" as the login of Claude Code / Codex.

A request carries the key as `Authorization: Bearer <key>` or `X-API-Key: <key>`. nginx checks it against
`nginx/keys/api_keys.map`; the gateway inside the sandbox checks it again against SHA-256 digests
(`secrets/gateway/api_keys`), so the agents working in the sandbox cannot read the keys that open it, and the
gateway stays closed even if it is reached without the proxy. Only `/healthz` answers without a key.

## Reaching it

```
claude mcp add --transport http sandbox1 https://sandbox1.example.org/mcp --header "Authorization: Bearer $KEY"
codex mcp add sandbox1 --url https://sandbox1.example.org/mcp --bearer-token-env-var SANDBOX_API_KEY
```

For `codex exec`, where nobody approves each tool call, add `default_tools_approval_mode = "approve"` under
`[mcp_servers.sandbox1]` in `~/.codex/config.toml`.

The remote MCP server offers the desktop tools of pcctl (`screenshot`, `click`, `move`, `drag`, `scroll`, `type`,
`key`, `actions`, `clipboard`, `windows`, `record`, `perf`) and four more that a remote client needs:

| Tool | |
|---|---|
| `shell` | run a command in the desktop session; `background:true` for GUI programs and long jobs |
| `files` | read / write / list files; `info` gives the download path |
| `log` | the activity journal: commands, file changes, prompts, desktop actions, per agent and per period |
| `agents` | which agents are running on the machine and what each is doing |
| `task` | hand a job to the sandbox's own Claude Code or Codex: a message and files in, its answer and the files it made out |

`files` with `action: read` returns text, pictures (as images) and any other file up to 8 MB inside the
result; `action: write` with `content_base64` uploads one.

### Tasks: messages and files in, answers and files out

`task` lets a client that only speaks MCP (Claude Code, Codex, claude.ai, any MCP client) give the sandbox a job
and get the result back in the same channel, without HTTP downloads:

```
task  action=start  agent=claude  message="Dal file produzione.csv fai grafico.png e report.xlsx"
                    files=[{name: "produzione.csv", content: "mese,pezzi,..."}]      wait_s=600
  -> "Task t-20261130-152723-8679 · claude · message 1 · answer · ~$0.18 at API prices
      1. out/grafico.png ...  2. out/report.xlsx ..."
     + grafico.png (as an image and as a file), report.xlsx (as a file)
task  action=reply  id=t-20261130-152723-8679  message="Aggiungi luglio" files=[{name: "luglio.csv", ...}]
task  action=result id=...      (a job still running after wait_s keeps running: ask again)
task  action=list
```

Each task has a folder `~/work/tasks/<id>/` with `in/` (the files sent) and `out/` (what the agent leaves for
the requester); a reply continues the same agent session (`claude --resume`, `codex exec resume`). Files up to
8 MB (24 MB per answer) come back inside the result as MCP resources, pictures also as images; larger ones
as download links (`/files/home/...`, same API key). The agent runs on the sandbox's own account and its
tokens show up in `/monitor/usage/agents`.

#### One container per session and per task

An agent never shares its machine. Every MCP session gets a container of its own the first time it uses the
desktop, `shell`, `files`, `record`, `log` or `agents`: the gateway asks the launcher for it (10-20 seconds the
first time) and from then on passes the session's calls on to the same gateway running in there, opened by a
key of that container's own, on a network that only the sandbox's gateway joins. Its files are at
`/s/<session id>/files/home/...` (the links the tools give already point there; same API key); the plain
`/files/...` paths are the sandbox's own container. The container is removed when the client ends the session
(`DELETE /mcp`) or after `SANDBOX_SESSION_IDLE_S` (1800 s) without calls, at most `SANDBOX_MAX_SESSIONS` (6) at
a time; a session that goes on afterwards gets it back on the same home. The session's `screen.mp4`, journal,
programs and usage come from its container. `task` is answered by the sandbox's gateway, and each task gets
its own container as below.

#### One container per task

Tasks never share an environment. The gateway does not run a task's agent itself: the `launcher` service,
the only one allowed to talk to Docker, starts a container for the task from the same image, and the agent
works there. Each task's container has

- its own desktop (GNOME Shell, pcctl, the live task window, its continuous screen recording);
- its own home (volume `<name>_workers`, sub-folder `<task id>`) and only its own task folder (volume
  `<name>_tasks`, sub-folder `<task id>`, at the same path `~/work/tasks/<id>/`); the gateway sees every task
  folder, a task's container only its own;
- its own network, `<name>_workers`: the internet, but not the gateway, the monitor, the launcher or the other
  tasks (no traffic between containers on it);
- limits: `SANDBOX_WORKER_CPUS` (default 0, no limit), `SANDBOX_WORKER_MEMORY` (8g), at most
  `SANDBOX_MAX_WORKERS` (6) at the same time (one more is refused with that reason); in `.env`.

So any number of tasks run side by side without seeing each other's screen, files or processes. A container
whose agent has answered is stopped after `SANDBOX_WORKER_IDLE_S` (300 s; its screen recording is closed
properly) and removed; its home stays, so `reply` later starts a new container on it and the agent goes on with
the same conversation. The logins of the sandbox (Claude Code, Codex) are copied into each container; when an
agent renews one, the launcher copies the renewed login to the sandbox's home and to the other running
containers. The monitor reads the containers' homes read-only: the session that started a task gets
`video/screen-<task id>.mp4` (that container's screen from start to end) and a section for it in
`log/journal.log`, `log/exec.log` and `log/usage.txt` (its CPU, memory, programs and tokens only).
`docker ps --filter label=sandbox.worker.project=<name>` lists the running ones. With `--gpu` the card is
given to the sandbox's own container only, not to the tasks' containers.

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

## On a Mac with Apple Silicon

`:cpu` and `:cpu-headless` are also built for `linux/arm64`, so Docker Desktop on an M1 – M5 Mac runs them
natively (no Rosetta, no emulation). They are the same images, with these differences:

- Blender is Ubuntu's package (5.0) instead of the 5.3 build from blender.org, which exists for x86-64 only;
- Docker on macOS does not give containers the Mac's GPU: the desktop and 3D are drawn by the CPU (see
  [Without a graphics card](#without-a-graphics-card)), and the screen recordings use software encoders;
- the CUDA images do not exist for the Mac.

On the Mac:

1. Install **Docker Desktop** for Apple silicon and start it. In *Settings > Resources* give it memory:
   every MCP session and every task runs in a container of its own of up to `SANDBOX_WORKER_MEMORY` (8 GB by
   default). With 8 GB for Docker set `SANDBOX_WORKER_MEMORY=3g` and `SANDBOX_MAX_WORKERS=2` in `.env`.
2. Copy `sandbox/sandboxctl` onto the Mac (it needs only the `python3` of the Xcode command line tools,
   `xcode-select --install`, or Homebrew's), then:
   ```
   python3 sandboxctl init ~/sandbox-mac --local --image tomp32/agent-sandbox:cpu   # or :cpu-headless
   ```
   It asks how Claude Code and Codex log in and starts the sandbox (the first pull is about 3 GB). If port
   443 is refused, add `--https-port 8443`.
3. `python3 sandboxctl connect ~/sandbox-mac --show` prints the commands below with the key filled in and
   saves the local CA as `local-ca.pem`.
4. **Claude Code**: `claude mcp add --transport http sandbox-local https://localhost/mcp --header
   "Authorization: Bearer <key>"`, started as `NODE_EXTRA_CA_CERTS=~/sandbox-mac/local-ca.pem claude`.
5. **Claude Desktop** (the app): its *custom connectors* are reached from Anthropic's cloud, which cannot see
   `localhost`; a sandbox on the Mac (or on a private network) goes into its configuration file instead,
   through `mcp-remote`, a bridge that needs Node.js (`brew install node`). *Settings > Developer > Edit
   Config* opens `~/Library/Application Support/Claude/claude_desktop_config.json`; put the block `connect`
   prints under `"mcpServers"`, with the full path of `npx` (`which npx`: the app does not see Homebrew's
   PATH), and restart the app. The same block works for a sandbox on a public domain (without
   `NODE_EXTRA_CA_CERTS`): custom connectors log in with OAuth, not with the sandbox's API key.

```json
{
  "mcpServers": {
    "sandbox-local": {
      "command": "/opt/homebrew/bin/npx",
      "args": ["-y", "mcp-remote@0.16.6", "https://localhost/mcp", "--header", "Authorization:${SANDBOX_AUTH}"],
      "env": {
        "SANDBOX_AUTH": "Bearer <key>",
        "NODE_EXTRA_CA_CERTS": "/Users/<you>/sandbox-mac/local-ca.pem"
      }
    }
  }
}
```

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
