"""MCP over HTTP: the same `pc` server, reachable from another machine (`pcctl mcp --http HOST:PORT`).

Meant for a machine that agents work on unattended (see sandbox/): a reverse proxy terminates TLS in front of
it and this process answers three things, all behind the same API key:

    POST /mcp            MCP "Streamable HTTP" transport: one JSON-RPC message in, one JSON answer out
    GET|PUT /files/home/PATH   download or upload a file, PATH relative to the home directory
    GET|PUT /files/root/PATH   the same with an absolute path (videos, models, renders: too big for MCP)
    GET /healthz         liveness, no key needed

Besides the desktop tools of the stdio server, remote clients get what a local agent has from its own harness
and a remote one lacks: `shell` (run a command in the desktop session), `files`, `log` (the activity journal)
and `agents` (who is working on the machine). Standard library only, like the rest of pcctl.

On a sandbox with session containers (PCCTL_SESSION_CONTAINERS=1, and a launcher: see pcctl/tasks.py) this
gateway is only the door: the first call of a session that needs the machine asks the launcher for a
container of the session's own, and every call of the session but `task` goes to the same gateway running in
there (its files at /s/<session id>/files/...). Tasks get containers of their own anyway.

API keys come from PCCTL_GATEWAY_KEYS (a file: one key per line, optionally `name:key`, or `name:sha256:<hex>`
to store only the digest of a key, `#` comments; read again whenever it changes) and/or PCCTL_GATEWAY_KEY (one or more keys, separated by commas). Without any key
the gateway answers only to loopback clients, unless it was started with --no-auth (for a proxy that already
authenticates).
"""

import base64
import hashlib
import hmac
import json
import mimetypes
import os
import re
import secrets
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlsplit

from . import __version__, agent, config, journal, sessionlog, tasks
from .client import Client, DaemonError, DaemonUnavailable
from .mcp import HEADLESS, Server, ToolError, _schema

MAX_BODY = 32 * 1024 * 1024  # one MCP message
MAX_UPLOAD = int(os.environ.get("PCCTL_GATEWAY_MAX_UPLOAD_MB") or 8192) * 1024 * 1024
SESSION_IDLE_S = 12 * 3600
MAX_SESSIONS = 64
OUTPUT_LIMIT = 30_000  # characters of command output returned to the model
INLINE_FILE_LIMIT = 256 * 1024  # bytes of a file returned through the `files` tool
JOBS_DIR = os.path.join(config.STATE_DIR, "jobs")
SESSION_CONTAINERS = (os.environ.get("PCCTL_SESSION_CONTAINERS") or "").strip().lower() in ("1", "true", "yes", "on")
LOCAL_TOOLS = {"task"}  # answered here even when the session has a container of its own
PREFIX_RE = re.compile(r"^/s/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
FORWARD_TIMEOUT = 2100  # a `shell` call may take 1800 s
HOME = os.path.expanduser("~")

REMOTE_INSTRUCTIONS = """\
`pc` is a remote machine set up for agents: a GNOME desktop (Wayland) that you see and drive with \
`screenshot`, `click`, `type`, `key`, `scroll`, `drag`, `actions`, `windows`, `clipboard`, plus `shell` to run \
commands on it, `files` to read and write its files, `record` for video, `perf` for load, `log` for the journal \
of everything agents did there and `agents` for who is working on it now.

Loop for the desktop: call `screenshot`, read coordinates off the returned image, act. Every action returns a \
fresh screenshot taken after the screen settled; pass `screenshot:false` when you do not need it, or use \
`actions` to run several steps and get one final image. Coordinates are pixels of the screenshot image you were \
shown (a "view", e.g. v3); `screenshot` with `region:[x,y,width,height]` zooms into an area at full resolution.

Start applications with `shell` (set `background:true`: a GUI program does not return), e.g. `blender`, \
`freecad`, `firefox https://…`, `ptyxis`; they open on the desktop you see. Prefer `shell` over the mouse \
whenever a command does the job (files, builds, scripted modelling with `blender -b --python`), and the \
desktop when the work is visual. The machine may have no graphics card: then 3D viewports are drawn by the \
CPU and are slow (`perf` tells whether a GPU is there); keep viewports small and scenes light, render with \
the CPU.

Files too big for a tool result (videos, models, renders) are served by this server with the same API key, at \
`/files/home/<path below the home directory>` or `/files/root/<absolute path>`: `files` with action `info` \
gives the URL path of a file. `record` makes a video of the screen \
(action=start / stop; ask stop for `frames` to see stills). Everything you do here is written to the journal.

The machine has its own agents (Claude Code, Codex) on its own account: `task` hands one of them a job with a \
message and files, and returns its answer with the files it produced (small ones inside the result, larger \
ones as download links); `reply` continues the same conversation. On a sandbox each task runs in a container \
of its own (its own desktop, files and network), so several tasks can run at the same time without seeing \
each other; the desktop tools above act on the sandbox's own screen, not on the tasks'. Use it to delegate \
whole jobs; use the tools above to do the work yourself."""

REMOTE_INSTRUCTIONS_HEADLESS = """\
`pc` is a remote machine set up for agents, without a desktop (a headless sandbox): `shell` runs commands on \
it, `files` reads and writes its files, `perf` reports its load (CPU, RAM, GPU, VRAM), `log` is the journal of \
everything agents did there and `agents` shows who is working on it now. There is no screen: programs with a \
window have no display, use their batch modes (`blender -b --python`, `freecadcmd`, `soffice --headless \
--convert-to`, `firefox --headless --screenshot`). `perf` tells whether a graphics card is there; without one, \
render with the CPU and keep scenes reasonable.

Files too big for a tool result (videos, models, renders) are served by this server with the same API key, at \
`/files/home/<path below the home directory>` or `/files/root/<absolute path>`: `files` with action `info` \
gives the URL path of a file. Everything you do here is written to the journal.

The machine has its own agents (Claude Code, Codex) on its own account: `task` hands one of them a job with a \
message and files, and returns its answer with the files it produced (small ones inside the result, larger \
ones as download links); `reply` continues the same conversation. On a sandbox each task runs in a container \
of its own (its own files and network), so several tasks can run at the same time without seeing each other; \
their work is recorded as it happens (journal, programs started, a terminal recording of each message). Use \
it to delegate whole jobs; use `shell` and `files` to do the work yourself."""

REMOTE_TOOLS = [
    {
        "name": "shell",
        "description": "Run a shell command (bash) on the machine, inside its desktop session, and return its exit "
        "code and output (stdout and stderr together; long output keeps its beginning and end). "
        "`background:true` starts it detached and returns at once with a job id and a log file: "
        "use it for GUI applications and for anything long, then read the log with another command. "
        "The working directory and the environment do not carry over between calls.",
        "inputSchema": _schema(
            {
                "command": {"type": "string", "description": "The command line, as you would type it in bash."},
                "cwd": {"type": "string", "description": "Working directory (default: the home directory)."},
                "timeout_s": {
                    "type": "number",
                    "description": "Kill the command after this many seconds (default 120, at most 1800).",
                },
                "background": {"type": "boolean", "description": "Start it detached and return immediately."},
                "stdin": {"type": "string", "description": "Text to feed to the command's standard input."},
            },
            ("command",),
        ),
        "annotations": {"title": "Run a command"},
    },
    {
        "name": "files",
        "description": "Files of the machine. action=read returns a text file (or a PNG/JPEG/WebP/GIF picture as an "
        "image); write creates or replaces a file (`content`, or `content_base64` for binary data, "
        "parent folders are created); list shows a folder; info gives size, date and the `/files/…` "
        "path from which the file can be downloaded over HTTP with the same API key (the way to "
        "fetch what is too big for a tool result). Paths are absolute or relative to the home "
        "directory.",
        "inputSchema": _schema(
            {
                "action": {"type": "string", "enum": ["read", "write", "list", "info"]},
                "path": {"type": "string"},
                "content": {"type": "string", "description": "write: the text to store."},
                "content_base64": {"type": "string", "description": "write: binary content, base64 encoded."},
                "append": {"type": "boolean", "description": "write: add to the end instead of replacing."},
                "offset": {"type": "integer", "description": "read: first line to return (1 = the first; default 1)."},
                "limit": {"type": "integer", "description": "read: number of lines (default 2000)."},
            },
            ("action", "path"),
        ),
        "annotations": {"title": "Files"},
    },
    {
        "name": "task",
        "description": "Give a job to an agent that runs on this machine (Claude Code or Codex, on the machine's own "
        "account) and get back its answer and the files it made. action=start sends a message with "
        "optional files (they land in the task's in/ folder) and waits up to `wait_s` seconds; "
        "action=reply sends a further message (and files) in the same conversation; action=result "
        "waits for and returns the answer of the last message, with the files of out/ (small ones "
        "inside the result, pictures also as images, larger ones as download links); action=list "
        "shows the tasks. A job still running after `wait_s` keeps running: ask again with "
        "action=result.",
        "inputSchema": _schema(
            {
                "action": {"type": "string", "enum": ["start", "reply", "result", "list"]},
                "message": {"type": "string", "description": "start / reply: what the agent should do."},
                "files": {
                    "type": "array",
                    "description": "start / reply: files for the agent, each {name, content} for "
                    "text or {name, content_base64} for binary data; names may contain folders.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string"},
                            "content": {"type": "string"},
                            "content_base64": {"type": "string"},
                        },
                        "required": ["name"],
                    },
                },
                "agent": {
                    "type": "string",
                    "enum": ["claude", "codex"],
                    "description": "start: which agent (default claude).",
                },
                "model": {"type": "string", "description": "start: the agent's model, if not its default."},
                "id": {"type": "string", "description": "reply / result: the task id that start returned."},
                "wait_s": {
                    "type": "number",
                    "description": "Seconds to wait for the answer before returning (default 90, "
                    "at most 1500; 0 = return at once).",
                },
                "files_inline": {
                    "type": "boolean",
                    "description": "result: put small files inside the result (default true); false = links only.",
                },
            },
            ("action",),
        ),
        "annotations": {"title": "Delegate a task to the machine's agent"},
    },
    {
        "name": "log",
        "description": "The activity journal of the machine: every shell command, file change, prompt and end of "
        "turn of the agents working on it, and every screenshot, click, key press and window action. "
        "Filter by time (`since`: 30m, 2h, today, 16:30, 2026-11-28), by agent, by kind (desktop, "
        "shell, file, look, agent, other) or by text; `summary` gives one block per agent session.",
        "inputSchema": _schema(
            {
                "since": {"type": "string"},
                "until": {"type": "string"},
                "agent": {"type": "string", "description": "claude, codex, other, manual, or one session key."},
                "kinds": {
                    "type": "string",
                    "description": "Comma separated: desktop, shell, file, look, agent, other.",
                },
                "grep": {"type": "string", "description": "Only entries containing this text."},
                "errors": {"type": "boolean", "description": "Only failed operations."},
                "changes": {
                    "type": "boolean",
                    "description": "Only what changed something (no screenshots, reads, searches, prompts).",
                },
                "limit": {"type": "integer", "description": "Newest N entries (default 60, at most 500)."},
                "summary": {"type": "boolean"},
            }
        ),
        "annotations": {"title": "Activity journal", "readOnlyHint": True},
    },
    {
        "name": "agents",
        "description": "The AI agents running on the machine right now (Claude Code, Codex): working, waiting for "
        "a person or idle, on what, and what each is doing at this moment.",
        "inputSchema": _schema({}),
        "annotations": {"title": "Agents", "readOnlyHint": True},
    },
]
REMOTE_NAMES = {t["name"] for t in REMOTE_TOOLS}


def _quiet(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except Exception:
        return None


def load_keys(environ=None):
    """{key: name} from PCCTL_GATEWAY_KEYS (file) and PCCTL_GATEWAY_KEY."""
    env = os.environ if environ is None else environ
    keys = {}
    path = env.get("PCCTL_GATEWAY_KEYS")
    if path:
        with open(path, encoding="utf-8") as f:
            for n, line in enumerate(f, 1):
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                name, sep, key = line.partition(":")
                if not sep:
                    name, key = f"key{n}", line
                if key.startswith("sha256:"):  # only the digest is stored: the file does not give keys away
                    digest = key[7:].strip().lower()
                    if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
                        raise ValueError(f"{path}:{n}: sha256: must be followed by 64 hexadecimal digits")
                    keys["sha256:" + digest] = name.strip() or f"key{n}"
                    continue
                if len(key.strip()) < 16:
                    raise ValueError(f"{path}:{n}: an API key must have at least 16 characters")
                keys[key.strip()] = name.strip() or f"key{n}"
    for n, item in enumerate((env.get("PCCTL_GATEWAY_KEY") or "").replace(",", " ").split(), 1):
        name, sep, key = item.partition(":")
        if not sep:
            name, key = f"env{n}", item
        if len(key) < 16:
            raise ValueError("PCCTL_GATEWAY_KEY: an API key must have at least 16 characters")
        keys[key] = name or f"env{n}"
    return keys


def session_env():
    """Environment for the commands of the `shell` tool: this process's own, refreshed from the file in which
    a supervised desktop session (sandbox/) publishes its display, bus and accounts, since those can change
    while the gateway keeps running (the compositor restarted, say)."""
    env = dict(os.environ)
    path = os.path.join(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}", "sandbox.env")
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                m = re.fullmatch(r"export ([A-Za-z_][A-Za-z0-9_]*)='(.*)'", line.rstrip("\n"))
                if m:
                    env[m.group(1)] = m.group(2).replace("'\\''", "'")
    except OSError:
        pass
    return env


def clip_output(text, limit=OUTPUT_LIMIT):
    if len(text) <= limit:
        return text
    head, tail = limit // 3, limit - limit // 3
    return f"{text[:head]}\n[... {len(text) - limit} characters left out ...]\n{text[-tail:]}"


def url_path(path):
    """Where the gateway serves a file: /files/home/... below the home directory, /files/root/... elsewhere."""
    from urllib.parse import quote

    if path == HOME or path.startswith(HOME + "/"):
        return "/files/home" + quote(path[len(HOME) :])
    return "/files/root" + quote(path)


def from_url(rest):
    """The file named by what follows /files/ in a URL, or None when it is neither home/... nor root/..."""
    space, _, tail = rest.partition("/")
    if space == "home":
        return os.path.normpath(os.path.join(HOME, tail.lstrip("/")))
    if space == "root":
        return os.path.normpath("/" + tail)
    return None


def resolve(path):
    """Absolute path of a file named by a client: absolute, `~/…`, or relative to the home directory."""
    path = os.path.expanduser(str(path or ""))
    if not os.path.isabs(path):
        path = os.path.join(HOME, path)
    return os.path.normpath(path)


class LockedClient(Client):
    """The daemon connection of a session, safe to use from the threads serving its concurrent requests."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.lock = threading.RLock()

    def call(self, method, **params):
        with self.lock:
            return super().call(method, **params)


class RemoteGone(Exception):
    """The session's container cannot be reached (removed, restarting): ask the launcher again."""


class Remote:
    """The container of one MCP session: the same gateway runs there, reached with that container's key."""

    def __init__(self, info, prefix):
        self.url, self.key, self.prefix = info["url"].rstrip("/"), info["key"], prefix
        self.container = info.get("container")
        self.msid = None
        self.n = 0
        self.lock = threading.Lock()

    def headers(self, fwd):
        h = {
            "Authorization": "Bearer " + self.key,
            "Content-Type": "application/json",
            "Accept": "application/json",
            "MCP-Protocol-Version": "2025-06-18",
            "X-Forwarded-Prefix": self.prefix,
        }
        if fwd and fwd[1]:
            h["X-Forwarded-Proto"], h["X-Forwarded-Host"] = fwd[0] or "http", fwd[1]
        if self.msid:
            h["Mcp-Session-Id"] = self.msid
        return h

    def post(self, msg, fwd, timeout=FORWARD_TIMEOUT):
        req = urllib.request.Request(self.url + "/mcp", json.dumps(msg).encode(), self.headers(fwd), method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                self.msid = r.headers.get("Mcp-Session-Id") or self.msid
                body = r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:  # its gateway restarted and forgot the session
                self.msid = None
            raise RemoteGone(f"HTTP {e.code}") from None
        except (OSError, ValueError) as e:
            raise RemoteGone(str(e)) from None
        return json.loads(body) if body.strip() else None

    def call(self, name, args, client_info, fwd):
        with self.lock:
            self.n += 1
            if self.msid is None:
                self.post(
                    {
                        "jsonrpc": "2.0",
                        "id": f"init-{self.n}",
                        "method": "initialize",
                        "params": {
                            "protocolVersion": "2025-06-18",
                            "capabilities": {},
                            "clientInfo": client_info or {"name": "pcctl-gateway"},
                        },
                    },
                    fwd,
                    timeout=60,
                )
                self.post({"jsonrpc": "2.0", "method": "notifications/initialized"}, fwd, timeout=60)
            n = self.n
        reply = self.post(
            {"jsonrpc": "2.0", "id": n, "method": "tools/call", "params": {"name": name, "arguments": args}}, fwd
        )
        if not isinstance(reply, dict) or "result" not in reply:
            err = (reply or {}).get("error") if isinstance(reply, dict) else None
            return {
                "content": [{"type": "text", "text": f"Error: {(err or {}).get('message') or 'no answer'}"}],
                "isError": True,
            }
        return reply["result"]

    def fetch(self, path):
        """A file of the container, as bytes (for the session's record of a video it made)."""
        from urllib.parse import quote

        req = urllib.request.Request(
            self.url + "/files/root" + quote(path), headers={"Authorization": "Bearer " + self.key}
        )
        with urllib.request.urlopen(req, timeout=600) as r:
            return r.read()


class RemoteServer(Server):
    """One MCP session of a remote client."""

    def __init__(self, sid, key_name, peer):
        super().__init__()
        self.sid, self.key_name, self.peer = sid, key_name, peer
        self.log = sessionlog.SessionLog(None if sid.startswith("anon-") else sid, key_name, peer)
        self.daemon = LockedClient(self.client_name)
        self.who = {"kind": "other", "key": f"other:remote-{self.log.id[:8]}"}
        self.daemon.agent = self.who
        self.client_label = f"remote:{key_name}@{peer}"
        self.daemon.name = self.client_label
        self.lock = threading.Lock()  # the views of the desktop tools
        self.used = time.monotonic()
        self.reply = None
        self.base_url = ""  # https://host:port as the client reached us (set per request)
        self.fwd = None  # (proto, host) as the client reached us
        self.client_info = {}
        self.remote = None  # the session's own container, once it has one
        self.containers = False  # whether the session works in a container of its own (Gateway)
        self.remote_lock = threading.Lock()

    def send(self, msg):
        self.reply = msg

    def handle(self, msg):
        """The answer to one JSON-RPC message, or None for a notification."""
        self.used = time.monotonic()
        if not isinstance(msg, dict) or "method" not in msg or msg.get("id") is None:
            return None
        method, params = msg["method"], msg.get("params") or {}
        if method == "tools/call" and params.get("name") in REMOTE_NAMES:
            return {
                "jsonrpc": "2.0",
                "id": msg["id"],  # may run for long: not under the views lock
                "result": self.call_tool(params.get("name"), params.get("arguments") or {}),
            }
        with self.lock:
            self.reply = None
            self.dispatch(msg)
            reply = self.reply
        if reply and method == "initialize" and "result" in reply:
            info = params.get("clientInfo") or {}
            self.client_info = info if isinstance(info, dict) else {}
            kind = agent.from_name(info.get("name")) or "other"
            self.who = {"kind": kind, "key": f"{kind}:remote-{self.log.id[:8]}"}
            self.log.client(info)
            self.daemon.agent = self.who
            self.client_label = f"remote:{info.get('name') or '?'}:{self.key_name}@{self.peer}"
            self.daemon.name = self.client_name = self.client_label
            reply["result"]["instructions"] = REMOTE_INSTRUCTIONS_HEADLESS if HEADLESS else REMOTE_INSTRUCTIONS
            reply["result"]["serverInfo"]["title"] = "pcctl remote machine"
        elif reply and method == "tools/list" and "result" in reply:
            reply["result"]["tools"] = reply["result"]["tools"] + REMOTE_TOOLS
        return reply

    def call_tool(self, name, args):
        """Every tool call, desktop or remote, goes into the session's record (sessionlog)."""
        t0 = time.monotonic()
        self.log.begin(name)
        try:
            if self.containers and tasks.LAUNCHER and name not in LOCAL_TOOLS:
                result = self.forward(name, args)
            else:
                result = super().call_tool(name, args)
        except Exception:
            self.log.finish()
            raise
        self.log.call(name, args, result, (time.monotonic() - t0) * 1000)
        return result

    # ------------------------------------------------------------------ the session's container
    def container(self):
        """The session's own container, started (or started again) by the launcher."""
        with self.remote_lock:
            if self.remote is None:
                info = tasks.launcher("POST", "/session", {"session": self.log.id}, timeout=300)
                self.remote = Remote(info, f"/s/{self.log.id}")
                self.log.fetch = self.remote.fetch
            return self.remote

    def forward(self, name, args):
        for attempt in (1, 2):
            try:
                remote = self.container()
                return remote.call(name, args, self.client_info, self.fwd)
            except tasks.TaskError as e:
                return {
                    "content": [{"type": "text", "text": f"Error: no machine for this session: {e}"}],
                    "isError": True,
                }
            except RemoteGone as e:
                with self.remote_lock:
                    self.remote = None  # removed while idle, or restarting: the launcher brings it back
                if attempt == 2:
                    return {
                        "content": [
                            {"type": "text", "text": f"Error: this session's machine does not answer ({e}); try again"}
                        ],
                        "isError": True,
                    }
        return None

    def end(self):
        """The client closed the session: its container can go."""
        if self.remote is not None:
            threading.Thread(
                target=lambda: _quiet(tasks.launcher, "POST", "/session/end", {"session": self.log.id}, timeout=30),
                daemon=True,
            ).start()

    # ------------------------------------------------------------------ journal
    def report(self, op, detail, ms=None, err=None, cwd=None):
        """Remote clients have no hooks: what they do outside the desktop is reported here, in the same form."""
        entry = {"op": op, "d": detail}
        if ms is not None:
            entry["ms"] = int(ms)
        if err:
            entry["err"] = str(err)[:500]
        try:
            # "remote" is not one of the hook events that hand out the performance note: it stays for the
            # tool result (see Server.call_tool)
            self.daemon.call(
                "hook", event="remote", client=self.client_label, session=self.sid[:12], cwd=cwd, ops=[entry]
            )
        except (DaemonError, DaemonUnavailable, OSError):
            pass

    # ------------------------------------------------------------------ tools
    def tool_shell(self, a):
        command = a.get("command")
        if not isinstance(command, str) or not command.strip():
            raise ToolError("shell needs a command")
        cwd = resolve(a["cwd"]) if a.get("cwd") else HOME
        if not os.path.isdir(cwd):
            raise ToolError(f"no such directory: {cwd}")
        from .activity import clip, redact

        detail = {"chars": len(command), "cmd": clip(redact(command))}
        argv = ["bash", "-c", command]
        if a.get("background"):
            os.makedirs(JOBS_DIR, mode=0o700, exist_ok=True)
            job = time.strftime("%H%M%S") + "-" + secrets.token_hex(2)
            log_path = os.path.join(JOBS_DIR, job + ".log")
            with open(log_path, "ab") as logf:
                proc = subprocess.Popen(
                    argv,
                    cwd=cwd,
                    stdin=subprocess.DEVNULL,
                    stdout=logf,
                    stderr=logf,
                    start_new_session=True,
                    env=session_env(),
                )
            threading.Thread(target=proc.wait, daemon=True).start()  # do not leave a zombie behind
            self.report("shell", {**detail, "bg": True}, cwd=cwd)
            time.sleep(0.4)
            early = proc.poll()
            text = f"Started in the background: job {job}, pid {proc.pid}, output -> {log_path}\n" + (
                f"It has already ended with exit code {early}."
                if early is not None
                else f"Follow it with `tail -n 40 {log_path}`; stop it with `kill {proc.pid}`."
            )
            return [{"type": "text", "text": text}]
        timeout = max(1.0, min(float(a.get("timeout_s") or 120), 1800.0))
        t0 = time.monotonic()
        proc = subprocess.Popen(
            argv,
            cwd=cwd,
            stdin=subprocess.PIPE if a.get("stdin") is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            env=session_env(),
        )
        timed_out = False
        try:
            out, _ = proc.communicate(
                (a.get("stdin") or "").encode() if a.get("stdin") is not None else None, timeout=timeout
            )
        except subprocess.TimeoutExpired:
            timed_out = True
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
            out, _ = proc.communicate()
        ms = (time.monotonic() - t0) * 1000
        text = clip_output(out.decode("utf-8", "replace"))
        code = proc.returncode
        detail["exit"] = code
        if timed_out:
            detail["interrupted"] = True
        self.report(
            "shell",
            detail,
            ms=ms,
            cwd=cwd,
            err=(
                f"timed out after {timeout:g} s"
                if timed_out
                else (text.strip().splitlines() or [f"exit {code}"])[-1]
                if code
                else None
            ),
        )
        head = (
            f"Timed out after {timeout:g} s and was killed (use background:true for long commands)."
            if timed_out
            else f"exit code {code}"
        ) + f" · {ms / 1000:.1f} s"
        return [{"type": "text", "text": head + ("\n" + text if text else "\n(no output)")}]

    def tool_files(self, a):
        action, path = a.get("action"), resolve(a.get("path"))
        if not a.get("path"):
            raise ToolError("files needs a path")
        if action == "list":
            try:
                names = sorted(os.listdir(path))
            except OSError as e:
                raise ToolError(f"cannot list {path}: {e.strerror}") from None
            lines = []
            for name in names[:1000]:
                try:
                    st = os.stat(os.path.join(path, name))
                except OSError:
                    lines.append(f"?           {name}")
                    continue
                kind = "/" if os.path.isdir(os.path.join(path, name)) else ""
                lines.append(
                    f"{st.st_size:>11}  {time.strftime('%Y-%m-%d %H:%M', time.localtime(st.st_mtime))}  {name}{kind}"
                )
            more = f"\n… and {len(names) - 1000} more" if len(names) > 1000 else ""
            return [{"type": "text", "text": f"{path} ({len(names)} entries)\n" + "\n".join(lines) + more}]
        if action == "info":
            try:
                st = os.stat(path)
            except OSError as e:
                raise ToolError(f"{path}: {e.strerror}") from None
            kind = "folder" if os.path.isdir(path) else (mimetypes.guess_type(path)[0] or "file")
            return [
                {
                    "type": "text",
                    "text": f"{path}\n{kind}, {st.st_size} bytes, modified "
                    f"{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(st.st_mtime))}\n"
                    f"download: GET {self.link(path)} on this server, with the same API key",
                }
            ]
        if action == "write":
            if a.get("content_base64") is not None:
                try:
                    data = base64.b64decode(a["content_base64"], validate=True)
                except ValueError:
                    raise ToolError("content_base64 is not valid base64") from None
            elif isinstance(a.get("content"), str):
                data = a["content"].encode()
            else:
                raise ToolError("write needs content or content_base64")
            existed = os.path.exists(path)
            try:
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "ab" if a.get("append") else "wb") as f:
                    f.write(data)
            except OSError as e:
                raise ToolError(f"cannot write {path}: {e.strerror}") from None
            self.report(
                "edit",
                {
                    "path": path,
                    "kind": "append" if a.get("append") else ("write" if existed else "create"),
                    "bytes": len(data),
                },
            )
            return [{"type": "text", "text": f"Wrote {len(data)} bytes to {path}."}]
        if action == "read":
            try:
                size = os.path.getsize(path)
                mime = mimetypes.guess_type(path)[0] or ""
                if mime in ("image/png", "image/jpeg", "image/webp", "image/gif"):
                    if size > 4 * 1024 * 1024:
                        raise ToolError(
                            f"{path} is a {size} byte picture: too big to return, fetch {self.link(path)} instead"
                        )
                    with open(path, "rb") as f:
                        data = f.read()
                    self.report("read", {"path": path})
                    return [
                        {"type": "text", "text": f"{path} ({mime}, {size} bytes)"},
                        {"type": "image", "data": base64.b64encode(data).decode(), "mimeType": mime},
                    ]
                first = max(1, int(a.get("offset") or 1))
                count = max(1, min(int(a.get("limit") or 2000), 20000))
                lines, total, used = [], 0, 0
                with open(path, "rb") as f:
                    if b"\0" in f.read(4096):
                        self.report("read", {"path": path})
                        blocks = tasks.file_blocks([(os.path.basename(path), path, size)], self.link)
                        how = (
                            "inside this result"
                            if blocks and blocks[0]["type"] == "resource"
                            else f"too big to return here: download {self.link(path)} with the same API key"
                        )
                        return [{"type": "text", "text": f"{path} ({mime or 'binary'}, {size} bytes), {how}"}] + blocks
                    f.seek(0)
                    for raw in f:
                        total += 1
                        if total < first or len(lines) >= count or used > INLINE_FILE_LIMIT:
                            continue
                        lines.append(raw.decode("utf-8", "replace").rstrip("\n"))
                        used += len(raw)
            except OSError as e:
                raise ToolError(f"cannot read {path}: {e.strerror}") from None
            self.report("read", {"path": path})
            last = first + len(lines) - 1
            note = "" if (first == 1 and last >= total) else f" (lines {first}-{last} of {total})"
            return [{"type": "text", "text": f"{path}{note}\n" + "\n".join(lines)}]
        raise ToolError("action must be read, write, list or info")

    def link(self, path):
        """Where a client downloads a file of this machine (with its API key)."""
        return (self.base_url or "") + url_path(path)

    def tool_task(self, a):
        action = a.get("action")
        wait = max(0.0, min(float(a.get("wait_s") if a.get("wait_s") is not None else 90), 1500.0))
        who = self.client_label
        try:
            if action == "list":
                return [{"type": "text", "text": tasks.listing()}]
            if action == "start":
                d, meta, _proc = tasks.create(
                    a.get("agent") or "claude", a.get("message"), a.get("files"), a.get("model"), session_env(), who
                )
                self.report(
                    "task",
                    {
                        "id": meta["id"],
                        "agent": meta["agent"],
                        "action": "start",
                        "files": len(meta["turns"][-1]["files_in"]),
                        "msg": a["message"][:300],
                    },
                    cwd=d,
                )
            elif action == "reply":
                d, meta, _proc = tasks.reply(a.get("id"), a.get("message"), a.get("files"), session_env(), who)
                self.report(
                    "task",
                    {
                        "id": meta["id"],
                        "agent": meta["agent"],
                        "action": "reply",
                        "files": len(meta["turns"][-1]["files_in"]),
                        "msg": a["message"][:300],
                    },
                    cwd=d,
                )
            elif action == "result":
                d = tasks.task_dir(a.get("id"))
                meta = tasks.load(d)
            else:
                raise ToolError("action must be start, reply, result or list")
            deadline = time.monotonic() + wait
            while True:
                st = tasks.state(d, meta)
                if not st["running"] or time.monotonic() >= deadline:
                    break
                time.sleep(1.0)
            if st["running"]:
                return [
                    {
                        "type": "text",
                        "text": tasks.summary(d, meta) + f"\nStill working. Ask again with "
                        f"task action=result id={meta['id']} (wait_s up to 1500).",
                    }
                ]
            n = st["turn"]
            done, code, msg, info = tasks.turn_result(d, meta, n)
            files = tasks.out_files(d)
            head = f"Task {meta['id']} · {meta['agent']} · message {n} · " + (
                "answer"
                if done and code == 0
                else "lost: the agent stopped without answering"
                if st.get("lost")
                else f"exit code {code}"
            )
            if info.get("total_cost_usd") is not None:
                head += f" · ~${info['total_cost_usd']:.2f} at API prices"
            lines = [head, "", msg or "", ""]
            if files:
                lines.append(f"Files in out/ ({len(files)}):")
                lines += [f"  {rel}  {tasks.human(size)}  {self.link(path)}" for rel, path, size in files]
            else:
                lines.append("No files in out/.")
            lines.append(f"\nContinue with task action=reply id={meta['id']}.")
            return [{"type": "text", "text": "\n".join(lines)}] + tasks.file_blocks(
                files, self.link, inline=a.get("files_inline") is not False
            )
        except tasks.TaskError as e:
            raise ToolError(str(e)) from None

    def tool_log(self, a):
        try:
            since = journal.parse_when(a["since"]) if a.get("since") else None
            until = journal.parse_when(a["until"]) if a.get("until") else None
        except ValueError as e:
            raise ToolError(str(e)) from None
        keep = journal.make_filter(
            agent=a.get("agent"),
            acts=bool(a.get("changes")),
            errors=bool(a.get("errors")),
            grep=a.get("grep"),
            since=since,
            until=until,
            kinds=a.get("kinds"),
        )
        if a.get("summary"):
            entries = journal.collect(keep, limit=0, since=since)
            return [{"type": "text", "text": journal.format_summary(entries) or "Nothing recorded."}]
        limit = max(1, min(int(a.get("limit") or 60), 500))
        entries = journal.collect(keep, limit=limit, since=since)
        if not entries:
            return [{"type": "text", "text": "No operations recorded match these filters."}]
        return [{"type": "text", "text": "\n".join(journal.format_entry(e, date=True) for e in entries)}]

    def tool_agents(self, _a):
        from . import agents

        return [{"type": "text", "text": agents.format_snapshot(self.daemon.call("agents"))}]


class Gateway:
    def __init__(self, keys=None, no_auth=False, keys_file=None, containers=None):
        self.keys = keys or {}
        self.containers = SESSION_CONTAINERS if containers is None else containers
        self.no_auth = no_auth
        self.keys_file = keys_file  # re-read when it changes: keys are added and revoked without a restart
        self.keys_stamp = self._stamp()
        self.sessions = {}
        self.lock = threading.Lock()
        self.started = time.time()

    # ------------------------------------------------------------------ authentication
    def _stamp(self):
        try:
            st = os.stat(self.keys_file) if self.keys_file else None
            return (st.st_mtime_ns, st.st_size, st.st_ino) if st else None
        except OSError:
            return None

    def refresh_keys(self):
        stamp = self._stamp()
        if stamp == self.keys_stamp:
            return
        self.keys_stamp = stamp
        try:
            self.keys = load_keys()
            print(f"API keys reloaded: {len(self.keys)}", file=sys.stderr, flush=True)
        except (ValueError, OSError) as e:  # a broken file locks everybody out rather than letting anybody in
            self.keys = {"\0unusable": "none"}
            print(f"API keys file unusable, all requests refused: {e}", file=sys.stderr, flush=True)

    def authenticate(self, headers, peer):
        """Name of the key that opens the door, or None."""
        if self.no_auth:
            return "no-auth"
        self.refresh_keys()
        given = (headers.get("X-API-Key") or "").strip()
        auth = headers.get("Authorization") or ""
        if not given and auth[:7].lower() == "bearer ":
            given = auth[7:].strip()
        if not self.keys:  # nothing configured: the machine itself only
            return "local" if peer in ("127.0.0.1", "::1") else None
        found = None
        digest = "sha256:" + hashlib.sha256(given.encode()).hexdigest()
        for key, name in self.keys.items():  # every key is compared, whatever the outcome
            if hmac.compare_digest(key.encode(), (digest if key.startswith("sha256:") else given).encode()):
                found = name
        return found if given else None

    # ------------------------------------------------------------------ sessions
    def session(self, sid, key_name, peer, create=False):
        with self.lock:
            now = time.monotonic()
            for old in [k for k, s in self.sessions.items() if now - s.used > SESSION_IDLE_S]:
                self.sessions.pop(old).daemon.close()
            if create:
                if len(self.sessions) >= MAX_SESSIONS:
                    oldest = min(self.sessions, key=lambda k: self.sessions[k].used)
                    self.sessions.pop(oldest).daemon.close()
                sid = str(uuid.uuid4())  # also the name of the session's folder (sessionlog)
                self.sessions[sid] = RemoteServer(sid, key_name, peer)
                self.sessions[sid].containers = self.containers
                return self.sessions[sid]
            if sid is None:  # a client that keeps no session: one shared by key and address
                sid = f"anon-{key_name}-{peer}"
                if sid not in self.sessions:
                    self.sessions[sid] = RemoteServer(sid, key_name, peer)
                    self.sessions[sid].containers = self.containers
            return self.sessions.get(sid)

    def drop(self, sid):
        with self.lock:
            s = self.sessions.pop(sid, None)
        if s:
            s.log.end()
            s.end()
            s.daemon.close()
        return s is not None

    def by_log_id(self, sid):
        with self.lock:
            for s in self.sessions.values():
                if s.log.id == sid:
                    return s
        return None


def make_handler(gw):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "pcctl-gateway"
        sys_version = ""

        def log_message(self, fmt, *args):  # one line per request on stderr, without keys or bodies
            sys.stderr.write(f"{time.strftime('%H:%M:%S')} {self.peer()} {fmt % args}\n")

        def peer(self):
            fwd = self.headers.get("X-Forwarded-For") if self.headers else None
            return (fwd.split(",")[0].strip() if fwd else self.client_address[0])[:64]

        # -------------------------------------------------------------- plumbing
        def answer(self, status, body=None, headers=None, ctype="application/json"):
            data = (
                b""
                if body is None
                else (body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode())
            )
            self.send_response(status)
            if data:
                self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if data and self.command != "HEAD":
                self.wfile.write(data)

        def refuse(self, status, message, headers=None):
            self.close_connection = True  # the request body may not have been read
            self.answer(status, {"error": message}, headers)

        def allowed(self):
            name = gw.authenticate(self.headers, self.client_address[0])
            if name is None:
                time.sleep(0.3)  # slow down guessing
                self.refuse(
                    401,
                    "missing or wrong API key: send `Authorization: Bearer <key>` or `X-API-Key: <key>`",
                    {"WWW-Authenticate": 'Bearer realm="pcctl"'},
                )
            return name

        def route(self):
            return unquote(urlsplit(self.path).path)

        # -------------------------------------------------------------- methods
        def do_GET(self):
            path = self.route()
            if path == "/healthz":
                try:  # alive means: the daemon behind the tools answers
                    c = Client("healthz", autostart=False, timeout=3)
                    c.call("ping")
                    c.close()
                except Exception:
                    return self.answer(503, {"ok": False, "error": "the pcctl daemon does not answer"})
                return self.answer(200, {"ok": True})
            name = self.allowed()
            if name is None:
                return None
            if path == "/mcp":
                return self.answer(
                    405,
                    {"error": "this server answers POST requests only (no event stream)"},
                    {"Allow": "POST, DELETE"},
                )
            if path.startswith("/s/"):
                return self.relay()
            if path.startswith("/files/"):
                target = from_url(path[len("/files/") :])
                if target is not None:
                    return self.send_file(target)
            return self.refuse(
                404, "not found: the endpoints are /mcp, /files/home/<path>, /files/root/<path> and /healthz"
            )

        do_HEAD = do_GET

        def do_DELETE(self):
            if self.allowed() is None:
                return None
            if self.route() != "/mcp":
                return self.refuse(404, "not found")
            gw.drop(self.headers.get("Mcp-Session-Id"))
            return self.answer(204)

        def do_PUT(self):
            name = self.allowed()
            if name is None:
                return None
            path = self.route()
            if path.startswith("/s/"):
                return self.relay()
            target = from_url(path[len("/files/") :]) if path.startswith("/files/") else None
            if target is None or path.endswith("/"):
                return self.refuse(404, "upload with PUT /files/home/<path> or /files/root/<absolute path>")
            return self.receive_file(target, name)

        def do_POST(self):
            name = self.allowed()
            if name is None:
                return None
            if self.route() != "/mcp":
                return self.refuse(404, "not found: POST goes to /mcp")
            try:
                length = int(self.headers.get("Content-Length") or -1)
            except ValueError:
                length = -1
            if length < 0:
                return self.refuse(411, "Content-Length is required")
            if length > MAX_BODY:
                return self.refuse(413, "message too large")
            try:
                msg = json.loads(self.rfile.read(length))
            except ValueError:
                return self.answer(
                    400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}
                )
            batch = msg if isinstance(msg, list) else [msg]
            first = any(isinstance(m, dict) and m.get("method") == "initialize" for m in batch)
            sid = self.headers.get("Mcp-Session-Id")
            sess = gw.session(sid, name, self.peer(), create=first)
            if sess is None:  # expired or unknown: the client starts a new session
                return self.answer(
                    404,
                    {
                        "jsonrpc": "2.0",
                        "id": None,
                        "error": {"code": -32001, "message": "unknown session: initialize again"},
                    },
                )
            host = self.headers.get("X-Forwarded-Host") or self.headers.get("Host")
            if host:
                proto = self.headers.get("X-Forwarded-Proto") or "http"
                prefix = self.headers.get("X-Forwarded-Prefix") or ""
                sess.base_url = f"{proto}://{host}" + (prefix if PREFIX_RE.match(prefix) else "")
                sess.fwd = (proto, host)
            replies = [r for r in (sess.handle(m) for m in batch) if r is not None]
            headers = {"Mcp-Session-Id": sess.sid} if not sess.sid.startswith("anon-") else {}
            if not replies:
                return self.answer(202, None, headers)
            return self.answer(200, replies if isinstance(msg, list) else replies[0], headers)

        # -------------------------------------------------------------- a session's container
        def relay(self):
            """/s/<session>/files/...: a file of that session's container (same key as for this server)."""
            import http.client

            raw = urlsplit(self.path)
            parts = raw.path.split("/", 3)  # "", "s", sid, rest
            sess = gw.by_log_id(parts[2]) if len(parts) == 4 else None
            if sess is None or sess.remote is None or not parts[3].startswith("files/"):
                return self.refuse(404, "no such session machine, or not a file path")
            target = urlsplit(sess.remote.url)
            conn = http.client.HTTPConnection(target.hostname, target.port or 80, timeout=600)
            headers = {"Authorization": "Bearer " + sess.remote.key}
            for h in ("Range", "Content-Length", "Content-Type"):
                if self.headers.get(h):
                    headers[h] = self.headers[h]
            try:
                conn.putrequest(
                    self.command, "/" + parts[3] + (("?" + raw.query) if raw.query else ""), skip_accept_encoding=True
                )
                for k, v in headers.items():
                    conn.putheader(k, v)
                conn.endheaders()
                left = int(self.headers.get("Content-Length") or 0) if self.command == "PUT" else 0
                while left > 0:
                    chunk = self.rfile.read(min(1 << 20, left))
                    if not chunk:
                        break
                    conn.send(chunk)
                    left -= len(chunk)
                r = conn.getresponse()
                self.send_response(r.status)
                for k in ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges"):
                    if r.getheader(k):
                        self.send_header(k, r.getheader(k))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                while self.command != "HEAD":
                    chunk = r.read(1 << 20)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
            except OSError as e:
                return self.refuse(502, f"the session's machine does not answer: {e}")
            finally:
                conn.close()
            return None

        # -------------------------------------------------------------- files
        def send_file(self, path):
            if os.path.isdir(path):
                try:
                    items = [
                        {
                            "name": n,
                            "dir": os.path.isdir(os.path.join(path, n)),
                            "size": os.path.getsize(os.path.join(path, n))
                            if os.path.isfile(os.path.join(path, n))
                            else None,
                        }
                        for n in sorted(os.listdir(path))
                    ]
                except OSError as e:
                    return self.refuse(403, f"cannot list: {e.strerror}")
                return self.answer(200, {"path": path, "entries": items})
            try:
                f = open(path, "rb")
            except OSError as e:
                return self.refuse(404 if isinstance(e, FileNotFoundError) else 403, f"{path}: {e.strerror}")
            with f:
                size = os.fstat(f.fileno()).st_size
                start, end, status = 0, size - 1, 200
                rng = self.headers.get("Range") or ""
                if rng.startswith("bytes=") and "," not in rng:  # one range: what video players ask for
                    a, _, b = rng[6:].partition("-")
                    try:
                        if a == "":
                            start = max(0, size - int(b))
                        else:
                            start, end = int(a), min(int(b), size - 1) if b else size - 1
                    except ValueError:
                        start, end = 0, size - 1
                    if start > end or start >= size:
                        return self.answer(416, None, {"Content-Range": f"bytes */{size}"})
                    status = 206
                self.send_response(status)
                self.send_header("Content-Type", mimetypes.guess_type(path)[0] or "application/octet-stream")
                self.send_header("Content-Length", str(end - start + 1))
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Cache-Control", "no-store")
                if status == 206:
                    self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
                self.end_headers()
                if self.command == "HEAD":
                    return None
                f.seek(start)
                left = end - start + 1
                while left > 0:
                    chunk = f.read(min(1 << 20, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
            return None

        def receive_file(self, path, key_name):
            try:
                length = int(self.headers.get("Content-Length") or -1)
            except ValueError:
                length = -1
            if length < 0:
                return self.refuse(411, "Content-Length is required")
            if length > MAX_UPLOAD:
                return self.refuse(413, f"larger than the upload limit of {MAX_UPLOAD >> 20} MB")
            tmp = f"{path}.part-{secrets.token_hex(4)}"
            existed = os.path.exists(path)
            try:
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(tmp, "wb") as f:
                    left = length
                    while left > 0:
                        chunk = self.rfile.read(min(1 << 20, left))
                        if not chunk:
                            raise ConnectionError("the upload ended early")
                        f.write(chunk)
                        left -= len(chunk)
                os.replace(tmp, path)
            except (OSError, ConnectionError) as e:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                return self.refuse(500 if isinstance(e, ConnectionError) else 403, f"cannot store {path}: {e}")
            try:  # uploads are changes to the machine: they belong in the journal
                c = Client(f"remote:{key_name}@{self.peer()}", autostart=False, timeout=3)
                c.agent = {"kind": "other", "key": "other:remote-upload"}
                c.call(
                    "hook",
                    event="remote",
                    client=c.name,
                    ops=[
                        {"op": "edit", "d": {"path": path, "kind": "upload" if existed else "create", "bytes": length}}
                    ],
                )
                c.close()
            except Exception:
                pass
            return self.answer(201 if not existed else 200, {"path": path, "bytes": length})

    return Handler


def parse_listen(text):
    host, sep, port = str(text).rpartition(":")
    if not sep:
        host, port = "127.0.0.1", text
    return host.strip("[]") or "0.0.0.0", int(port)


def main(listen="127.0.0.1:8765", no_auth=False):
    try:
        host, port = parse_listen(listen)
        keys = load_keys()
    except (ValueError, OSError) as e:
        print(f"pcctl: {e}", file=sys.stderr)
        return 2
    gw = Gateway(keys, no_auth=no_auth, keys_file=os.environ.get("PCCTL_GATEWAY_KEYS"))

    class HTTPServer(ThreadingHTTPServer):
        daemon_threads = True
        allow_reuse_address = True
        request_queue_size = 64

    if ":" in host:
        import socket

        HTTPServer.address_family = socket.AF_INET6
    try:
        httpd = HTTPServer((host, port), make_handler(gw))
    except OSError as e:
        print(f"pcctl: cannot listen on {listen}: {e}", file=sys.stderr)
        return 1
    who = (
        "without authentication (--no-auth)"
        if no_auth
        else f"{len(keys)} API key(s)"
        if keys
        else "no API key configured: loopback clients only"
    )
    print(f"pcctl {__version__} MCP gateway on http://{host}:{port}/mcp, {who}", file=sys.stderr, flush=True)
    signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=httpd.shutdown, daemon=True).start())
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    httpd.server_close()
    return 0
