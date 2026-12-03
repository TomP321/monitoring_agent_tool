"""Remote tool descriptions, schemas and instruction texts."""

from ..mcp import schema
from ..mcp.models import Wire
from ..mcp.schema_values import FrozenList, definition, wire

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


def records() -> list[Wire]:
    """Create the legacy remote tool records."""
    return [
        {
            "name": "shell",
            "description": "Run a shell command (bash) on the machine, inside its desktop session, and return its exit "
            "code and output (stdout and stderr together; long output keeps its beginning and end). "
            "`background:true` starts it detached and returns at once with a job id and a log file: "
            "use it for GUI applications and for anything long, then read the log with another command. "
            "The working directory and the environment do not carry over between calls.",
            "inputSchema": schema(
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
            "inputSchema": schema(
                {
                    "action": {"type": "string", "enum": ["read", "write", "list", "info"]},
                    "path": {"type": "string"},
                    "content": {"type": "string", "description": "write: the text to store."},
                    "content_base64": {"type": "string", "description": "write: binary content, base64 encoded."},
                    "append": {"type": "boolean", "description": "write: add to the end instead of replacing."},
                    "offset": {
                        "type": "integer",
                        "description": "read: first line to return (1 = the first; default 1).",
                    },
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
            "inputSchema": schema(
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
            "inputSchema": schema(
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
            "inputSchema": schema({}),
            "annotations": {"title": "Agents", "readOnlyHint": True},
        },
    ]


REMOTE_DEFINITIONS = tuple(definition(record) for record in records())
REMOTE_TOOLS = FrozenList(wire(tool) for tool in REMOTE_DEFINITIONS)
REMOTE_NAMES = frozenset(tool.name for tool in REMOTE_DEFINITIONS)
