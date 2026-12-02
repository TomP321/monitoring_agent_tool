# Reaching a sandbox: MCP tools, tasks, files

[Back to the quick start](../../README.md) · [all the guides](../README.md)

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
  `SANDBOX_MAX_WORKERS` (6) at the same time; in `.env`. At the limit, the container of a task whose agent
  has answered gives its place to the new one (the one idle the longest; `reply` brings it back on the same
  home), and so does a session without calls for two minutes. Only when all are working is one more refused,
  with that reason.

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
