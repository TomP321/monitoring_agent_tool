# The record: free inside, on record outside

[Back to the quick start](../../README.md) · [all the guides](../README.md)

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
