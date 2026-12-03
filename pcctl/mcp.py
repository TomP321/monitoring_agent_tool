"""MCP server (stdio, JSON-RPC 2.0) exposing the desktop to Claude Code, Codex and any other MCP client.

Hand-written on the standard library on purpose: no SDK, no pip, no Node, so it keeps working across agent
updates and reinstalls. The server is a thin client of the pcctl daemon.
"""

import json
import os
import sys
import threading

from . import __version__, agent, config
from .client import Client, DaemonError, DaemonUnavailable

PROTOCOLS = ["2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"]

INSTRUCTIONS = """\
`pc` gives you eyes and hands on the user's real desktop (GNOME on Wayland) plus live hardware telemetry. \
Prefer it over ad-hoc screenshot/xdotool/ydotool hacks: those do not work on this machine.

Loop: call `screenshot`, read coordinates off the returned image, act (`click`, `type`, `key`, `scroll`, \
`drag`). Every action returns a fresh screenshot taken after the screen settled, so you always see the result; \
pass `screenshot:false` when you do not need it, or use `actions` to run several steps and get one final image.

Coordinates are pixels of the screenshot image you were shown (each image is a "view" with an id such as v3; \
actions use the latest view unless you pass `view`). The image is downscaled from the real screen, so for small \
text or precise targets zoom first: `screenshot` with `region:[x,y,width,height]` returns that area at full \
resolution as a new view.

Monitors: there may be several, and one of them is yours. Leave `monitor` out and you work on the monitor the \
user set aside for agents (normally the second one); the other stays theirs, e.g. for the video they are \
watching. Open and move the windows you need onto your monitor (`windows` with action `monitor:N`) rather than \
working where the user is; name another monitor only when the task is there or the user says so.

Keyboard: `key` takes combos like "ctrl+s", "alt+F4", "super", "ctrl+shift+t" (space-separated for a sequence); \
`type` types text in the active keyboard layout (emoji/unusual characters are pasted through the clipboard). \
Shortcuts are usually faster and more reliable than clicking through menus. The pointer jumps to where you \
`move` or `click`; when the user should SEE it travel, give `move` a `duration_ms` and it glides. Apps are best \
launched from your shell (e.g. `gtk-launch firefox`, `xdg-open file`), then driven here; `windows` lists/focuses/moves windows.

Video: `record` captures a monitor to a WebM file while you keep working (action=start, later action=stop); \
you cannot play a video, so ask `stop` for `frames` to get stills spread over it. Use it for things that happen \
over time (an animation, a transition, a demo of what you did); for one moment `screenshot` is the tool.

Telemetry: `perf` reports CPU, RAM, GPU, VRAM, temperatures and top processes. When load, memory or \
temperatures change substantially, a "PERF CHANGE" note is appended to tool results; take it into account \
(e.g. before starting something heavy, or if your own job is the cause).

The user sees everything you do on their screen and shares the same mouse and keyboard; while you are watching \
or controlling a monitor, a coloured band frames that monitor (it is not part of your screenshots) and GNOME \
shows its orange indicator. Do not act on windows unrelated to the task. The same features are available from a shell as \
the `pcctl` command (`pcctl --help`)."""


# A machine without a desktop (the headless sandbox images): nothing to see or drive, only the telemetry.
HEADLESS = (os.environ.get("PCCTL_HEADLESS") or "").strip().lower() in ("1", "true", "yes", "on") or (
    os.environ.get("SANDBOX_DESKTOP") or ""
).strip().lower() in ("0", "false", "no", "off")
HEADLESS_INSTRUCTIONS = """\
`pc` is running on a machine without a desktop (a headless sandbox): there is no screen, mouse or keyboard, so \
there are no screenshot, input, window or recording tools. `perf` reports CPU, RAM, GPU, VRAM, temperatures \
and the top processes; when load, memory or temperatures change substantially a "PERF CHANGE" note is appended \
to tool results. Work in the shell; programs with a window have no display here, use their batch modes \
(`blender -b --python`, `freecadcmd`, `soffice --headless --convert-to`, `firefox --headless --screenshot`)."""


def _schema(props, required=()):
    return {"type": "object", "properties": props, "required": list(required), "additionalProperties": False}


VIEW = {
    "type": "string",
    "description": "View id the coordinates refer to (default: the latest screenshot). "
    'Use "screen" for raw pixels of `monitor`.',
}
MONITOR = {
    "type": ["integer", "string"],
    "description": "Monitor index (0 = primary) or connector name. Leave it out to work on the monitor the "
    "user set aside for agents (normally the second one, so the primary stays theirs): "
    "name another one only when the task is there.",
}
SHOT = {"type": "boolean", "description": "Return a screenshot after the action (default true)."}
WAIT = {
    "type": "integer",
    "description": "Extra milliseconds to wait before the post-action screenshot "
    "(e.g. 1500 when something slow was triggered).",
}
MODS = {"type": "string", "description": 'Modifiers held during the action, e.g. "ctrl" or "ctrl+shift".'}
XY = {
    "x": {"type": "number", "description": "X in view pixels."},
    "y": {"type": "number", "description": "Y in view pixels."},
}

STEP_PROPS = {
    "action": {"type": "string", "enum": ["click", "move", "drag", "scroll", "type", "key", "wait"]},
    **XY,
    "button": {"type": "string", "enum": ["left", "right", "middle", "back", "forward"]},
    "count": {"type": "integer", "description": "1 = click, 2 = double click, 3 = triple click."},
    "modifiers": MODS,
    "to_x": {"type": "number"},
    "to_y": {"type": "number"},
    "duration_ms": {
        "type": "integer",
        "description": "move: glide to the point in this many milliseconds instead "
        "of jumping. drag: duration of the drag (default 500).",
    },
    "direction": {"type": "string", "enum": ["up", "down", "left", "right"]},
    "amount": {"type": "integer", "description": "Scroll notches (default 3)."},
    "text": {"type": "string"},
    "enter": {"type": "boolean"},
    "paste": {"type": "boolean"},
    "keys": {"type": "string"},
    "repeat": {"type": "integer"},
    "ms": {"type": "integer", "description": "For wait: milliseconds."},
}

TOOLS = [
    {
        "name": "screenshot",
        "description": "Capture the screen (or one monitor / a zoomed region) and return it as an image. "
        "The result names a view id; coordinates passed to other tools are pixels of that image. "
        "Use `region` (in coordinates of the current view) to zoom into an area at full resolution.",
        "inputSchema": _schema(
            {
                "monitor": {**MONITOR, "description": MONITOR["description"] + ' "all" returns every monitor.'},
                "region": {
                    "type": "array",
                    "items": {"type": "number"},
                    "minItems": 4,
                    "maxItems": 4,
                    "description": "[x, y, width, height] in pixels of `view`: zoom into this area.",
                },
                "view": VIEW,
                "wait_ms": {
                    "type": "integer",
                    "description": "Wait this long, then until the screen is still, before capturing.",
                },
                "max_side": {
                    "type": "integer",
                    "description": "Longest image side in pixels (default 1568; 0 = native resolution).",
                },
            }
        ),
        "annotations": {"title": "Screenshot", "readOnlyHint": True},
    },
    {
        "name": "record",
        "description": "Record a monitor to a video file (WebM, or MP4/H.264 with format=mp4 or a .mp4 path: "
        "the one to pick when the video is for the user to share). action=start begins and returns "
        "at once: keep "
        "working with the other tools, then action=stop ends it and returns the file path, duration "
        "and size (it also stops by itself after `seconds`, or after the configured limit). You "
        "cannot play a video: pass `frames` to stop, or use action=frames later, to receive that "
        "many stills spread evenly over the recording. action=status lists recordings. Use it for "
        "what happens over time (animations, transitions, a demo of your work, a glitch that "
        "flashes by); for a single moment use `screenshot`.",
        "inputSchema": _schema(
            {
                "action": {"type": "string", "enum": ["start", "stop", "status", "frames"]},
                "monitor": MONITOR,
                "seconds": {"type": "number", "description": "start: stop automatically after this many seconds."},
                "fps": {"type": "integer", "description": "start: frames per second at most (default 30)."},
                "max_side": {
                    "type": "integer",
                    "description": "start: longest side of the video in pixels (default: "
                    "the monitor's resolution). frames: longest side of "
                    "the stills (default 1024).",
                },
                "path": {
                    "type": "string",
                    "description": "start: file to write, .webm or .mp4 (default: a new file "
                    "in the user's Videos/pcctl folder). frames: video file to "
                    "read.",
                },
                "format": {
                    "type": "string",
                    "enum": ["webm", "mp4"],
                    "description": "start: container when `path` does not say (default: the user's setting, "
                    "normally webm).",
                },
                "id": {
                    "type": "string",
                    "description": "stop / frames: recording id (default: the running or latest one).",
                },
                "frames": {
                    "type": "integer",
                    "description": "stop / frames: number of stills to return (frames: default 6, at most 12).",
                },
            },
            ("action",),
        ),
        "annotations": {"title": "Record screen"},
    },
    {
        "name": "click",
        "description": "Move the pointer to (x, y) and click. Returns a screenshot of the result.",
        "inputSchema": _schema(
            {
                **XY,
                "button": STEP_PROPS["button"],
                "count": STEP_PROPS["count"],
                "modifiers": MODS,
                "view": VIEW,
                "screenshot": SHOT,
                "wait_ms": WAIT,
            },
            ("x", "y"),
        ),
        "annotations": {"title": "Click"},
    },
    {
        "name": "move",
        "description": "Move the pointer to (x, y) without clicking (hover: tooltips, menus). It jumps there; "
        "with duration_ms it glides along a straight line so that the user can follow it: use "
        "that whenever the user wants to SEE the pointer move (e.g. 800 for a short hop, 2000 "
        "across the screen; several moves in `actions` draw a path).",
        "inputSchema": _schema(
            {
                **XY,
                "duration_ms": {
                    "type": "integer",
                    "description": "Glide there in this many milliseconds (0 or absent = jump). At most 30000.",
                },
                "view": VIEW,
                "screenshot": SHOT,
                "wait_ms": WAIT,
            },
            ("x", "y"),
        ),
        "annotations": {"title": "Move pointer"},
    },
    {
        "name": "drag",
        "description": "Press at (x, y), drag to (to_x, to_y) and release (move windows, select text, sliders, "
        "drag and drop).",
        "inputSchema": _schema(
            {
                **XY,
                "to_x": {"type": "number"},
                "to_y": {"type": "number"},
                "button": STEP_PROPS["button"],
                "modifiers": MODS,
                "duration_ms": {"type": "integer", "description": "Drag duration (default 500)."},
                "view": VIEW,
                "screenshot": SHOT,
                "wait_ms": WAIT,
            },
            ("x", "y", "to_x", "to_y"),
        ),
        "annotations": {"title": "Drag"},
    },
    {
        "name": "scroll",
        "description": "Scroll the mouse wheel, optionally after moving the pointer to (x, y).",
        "inputSchema": _schema(
            {
                "direction": STEP_PROPS["direction"],
                "amount": STEP_PROPS["amount"],
                **XY,
                "modifiers": MODS,
                "view": VIEW,
                "screenshot": SHOT,
                "wait_ms": WAIT,
            },
            ("direction",),
        ),
        "annotations": {"title": "Scroll"},
    },
    {
        "name": "type",
        "description": "Type text into the focused application using real key events in the active keyboard "
        "layout. Newlines press Enter. Set `paste` for long text (sent through the clipboard, much "
        'faster; in terminals also set paste_keys to "ctrl+shift+v").',
        "inputSchema": _schema(
            {
                "text": {"type": "string"},
                "enter": {"type": "boolean", "description": "Press Enter after the text."},
                "paste": {"type": "boolean"},
                "paste_keys": {"type": "string", "description": "Paste shortcut (default ctrl+v)."},
                "screenshot": SHOT,
                "wait_ms": WAIT,
            },
            ("text",),
        ),
        "annotations": {"title": "Type text"},
    },
    {
        "name": "key",
        "description": 'Press keys or shortcuts: "enter", "ctrl+c", "alt+tab", "super", "ctrl+shift+t", '
        '"F5". Several presses in order: separate with spaces ("ctrl+a ctrl+c").',
        "inputSchema": _schema(
            {
                "keys": {"type": "string"},
                "repeat": {"type": "integer", "description": "Repeat the sequence N times."},
                "screenshot": SHOT,
                "wait_ms": WAIT,
            },
            ("keys",),
        ),
        "annotations": {"title": "Press keys"},
    },
    {
        "name": "actions",
        "description": "Run several input steps in order and return one screenshot at the end. Each step is an "
        "object with `action` (click, move, drag, scroll, type, key, wait) plus that action's "
        'parameters, e.g. [{"action":"click","x":400,"y":300},{"action":"key",'
        '"keys":"ctrl+a"},{"action":"type","text":"hello","enter":true}]. '
        "Use only when you do not need to look between steps.",
        "inputSchema": _schema(
            {
                "steps": {
                    "type": "array",
                    "minItems": 1,
                    "items": {"type": "object", "properties": STEP_PROPS, "required": ["action"]},
                },
                "view": VIEW,
                "screenshot": SHOT,
                "wait_ms": WAIT,
            },
            ("steps",),
        ),
        "annotations": {"title": "Run input steps"},
    },
    {
        "name": "clipboard",
        "description": "Read the system clipboard (text, or an image if that is what was copied) or set its text. "
        "Tip: select + ctrl+c in an app, then `get`, is the fastest way to read text exactly.",
        "inputSchema": _schema(
            {
                "action": {"type": "string", "enum": ["get", "set"]},
                "text": {"type": "string", "description": "Text to place on the clipboard (set)."},
            },
            ("action",),
        ),
        "annotations": {"title": "Clipboard"},
    },
    {
        "name": "windows",
        "description": "List open windows (id, title, app, monitor, geometry, state) or act on one selected by "
        "`id` or by `match` (text contained in its title/app): focus, close, move, resize, "
        "minimize, unminimize, maximize, unmaximize, fullscreen, unfullscreen, above, unabove, "
        "monitor:N, workspace:N. Geometry is in desktop coordinates.",
        "inputSchema": _schema(
            {
                "action": {"type": "string", "description": "list (default) or one of the actions."},
                "id": {"type": "integer"},
                "match": {"type": "string"},
                "x": {"type": "integer"},
                "y": {"type": "integer"},
                "width": {"type": "integer"},
                "height": {"type": "integer"},
                "screenshot": {"type": "boolean", "description": "Screenshot after acting (default true)."},
            }
        ),
        "annotations": {"title": "Windows"},
    },
    {
        "name": "perf",
        "description": "System telemetry: CPU, RAM, swap, GPU, VRAM, temperatures, power and the top processes. "
        "detail=now (default), history (downsampled series for the last `seconds`), events "
        "(recent substantial changes).",
        "inputSchema": _schema(
            {
                "detail": {"type": "string", "enum": ["now", "history", "events"]},
                "seconds": {"type": "integer", "description": "History window (default 300)."},
                "top": {"type": "integer", "description": "Processes per ranking (default 5)."},
            }
        ),
        "annotations": {"title": "Performance", "readOnlyHint": True},
    },
]


DESKTOP_TOOLS = {t["name"] for t in TOOLS} - {"perf"}


class ToolError(Exception):
    pass


class Server:
    def __init__(self):
        self.cfg = config.load()
        self.client_name = f"mcp:{os.getpid()}"
        self.daemon = Client(self.client_name)
        self.daemon.agent = agent.detect(fallback="other")
        self.views = {}
        self.view_order = []
        self.view_n = 0
        self.out_lock = threading.Lock()

    # ------------------------------------------------------------------ transport
    def send(self, msg):
        with self.out_lock:
            sys.stdout.write(json.dumps(msg, ensure_ascii=False) + "\n")
            sys.stdout.flush()

    def run(self):
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                self.send({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}})
                continue
            for m in msg if isinstance(msg, list) else [msg]:
                self.dispatch(m)
        return 0

    def dispatch(self, msg):
        if not isinstance(msg, dict) or "method" not in msg:
            return
        mid, method, params = msg.get("id"), msg["method"], msg.get("params") or {}
        if mid is None:
            return  # notification: nothing to answer
        try:
            if method == "initialize":
                want = params.get("protocolVersion")
                info = params.get("clientInfo") or {}
                if info.get("name"):
                    self.client_name = f"mcp:{info['name']}:{os.getpid()}"
                    self.daemon.name = self.client_name
                    self.daemon.agent = agent.detect(hint=info["name"], fallback="other")
                result = {
                    "protocolVersion": want if want in PROTOCOLS else PROTOCOLS[0],
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "pc", "title": "pcctl desktop control", "version": __version__},
                    "instructions": HEADLESS_INSTRUCTIONS if HEADLESS else for_client(INSTRUCTIONS, self.cfg),
                }
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {
                    "tools": [t for t in TOOLS if t["name"] not in DESKTOP_TOOLS]
                    if HEADLESS
                    else for_client(TOOLS, self.cfg)
                }
            elif method == "tools/call":
                result = self.call_tool(params.get("name"), params.get("arguments") or {})
            elif method == "resources/list":
                result = {"resources": []}
            elif method == "resources/templates/list":
                result = {"resourceTemplates": []}
            elif method == "prompts/list":
                result = {"prompts": []}
            else:
                self.send(
                    {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"method not found: {method}"}}
                )
                return
        except Exception as e:  # never let one request kill the server
            self.send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32603, "message": f"{type(e).__name__}: {e}"}})
            return
        self.send({"jsonrpc": "2.0", "id": mid, "result": result})

    # ------------------------------------------------------------------ views
    def add_view(self, shot):
        self.view_n += 1
        vid = f"v{self.view_n}"
        rx, ry, rw, rh = shot["region"]
        self.views[vid] = {
            "id": vid,
            "monitor": shot["monitor"],
            "rx": rx,
            "ry": ry,
            "rw": rw,
            "rh": rh,
            "sx": shot["sx"],
            "sy": shot["sy"],
            "w": shot["width"],
            "h": shot["height"],
            "full": [rx, ry, rw, rh] == [0, 0] + list(shot["monitor_size"]),
            "max_side": shot.get("_max_side"),
        }
        self.view_order.append(vid)
        for old in self.view_order[:-40]:
            self.views.pop(old, None)
        self.view_order = self.view_order[-40:]
        return self.views[vid]

    def get_view(self, vid=None, required=True):
        if vid in (None, ""):
            if self.view_order:
                return self.views[self.view_order[-1]]
            if required:
                raise ToolError(
                    "no screenshot taken yet in this session: call `screenshot` first so the "
                    "coordinates have an image to refer to"
                )
            return None
        if vid not in self.views:
            raise ToolError(
                f"unknown view {vid!r}; known views: {', '.join(self.view_order[-8:]) or 'none'} "
                "(take a new screenshot)"
            )
        return self.views[vid]

    def to_monitor(self, args, x, y):
        """(monitor, px, py) for a coordinate given in the caller's chosen view."""
        if args.get("view") == "screen":
            return args.get("monitor"), float(x), float(y)
        v = self.get_view(args.get("view"))
        if not (-2 <= x <= v["w"] + 2 and -2 <= y <= v["h"] + 2):
            raise ToolError(
                f"({x}, {y}) is outside view {v['id']} ({v['w']}x{v['h']} px). Coordinates must be "
                "pixels of the screenshot image; take a new screenshot if unsure."
            )
        return v["monitor"], v["rx"] + float(x) * v["sx"], v["ry"] + float(y) * v["sy"]

    # ------------------------------------------------------------------ screenshots
    def shoot(self, monitor=None, region=None, max_side=None, wait=None):
        params = {"monitor": monitor, "region": region, "wait": wait}
        if max_side is not None:
            params["max_side"] = max_side
            if max_side == 0:
                params["max_pixels"] = 0
        shot = self.daemon.call("screenshot", **params)
        shot["_max_side"] = max_side
        return shot, self.add_view(shot)

    def describe(self, shot, view, note=None):
        mons = shot.get("monitors") or []
        me = next((m for m in mons if m["index"] == view["monitor"]), None) or {}
        scale = view["sx"]
        line = (
            f"view {view['id']}: monitor {view['monitor']} ({me.get('connector', '?')}, "
            f"{me.get('width', '?')}x{me.get('height', '?')}"
            f"{', primary' if me.get('primary') else ''}) "
        )
        if not view["full"]:
            line += f"region x={view['rx']} y={view['ry']} {view['rw']}x{view['rh']} of the monitor, "
        line += f"image {view['w']}x{view['h']} px"
        line += f", 1 image px = {scale:.2f} screen px" if abs(scale - 1) > 0.01 else ", native resolution"
        lines = [(note + " " if note else "") + line + ". Coordinates for other tools = pixels of this image."]
        others = [m for m in mons if m["index"] != view["monitor"]]
        if others:
            lines.append(
                "Other monitors: "
                + "; ".join(
                    f"{m['index']} = {m['connector']} {m['width']}x{m['height']} at desktop ({m['x']},{m['y']})"
                    for m in others
                )
                + " (use `monitor` to capture them)."
            )
        sh = shot.get("shell") or {}
        bits = []
        foc = sh.get("focused")
        if foc:
            bits.append(f"focused window: {foc.get('title')!r} [{foc.get('wm_class')}] on monitor {foc.get('monitor')}")
        ptr = sh.get("pointer")
        if ptr and me:
            px = (ptr[0] - me.get("x", 0)) * me.get("scale", 1)
            py = (ptr[1] - me.get("y", 0)) * me.get("scale", 1)
            if view["rx"] <= px < view["rx"] + view["rw"] and view["ry"] <= py < view["ry"] + view["rh"]:
                bits.append(f"pointer at ({(px - view['rx']) / view['sx']:.0f}, {(py - view['ry']) / view['sy']:.0f})")
            else:
                bits.append("pointer is outside this view")
        if sh.get("overview"):
            bits.append("Activities overview is open")
        if sh.get("locked"):
            bits.append("SCREEN IS LOCKED")
        if bits:
            lines.append("; ".join(bits) + ".")
        return "\n".join(lines)

    def image_block(self, shot):
        return {"type": "image", "data": shot["data"], "mimeType": shot["mime"]}

    def after_shot(self, args, monitor=None, default=True, full=False):
        """Post-action screenshot with the same framing as the view the action referred to."""
        want = args.get("screenshot")
        if want is None:
            want = default and feedback_default(self.cfg)
        if not want:
            return []
        wait = {}
        if args.get("wait_ms"):
            wait["settle_ms"] = int(args["wait_ms"])
            wait["max_ms"] = int(args["wait_ms"]) + self.cfg["stable_max_ms"]
        base = None
        if args.get("view") not in (None, "", "screen"):
            base = self.views.get(args["view"])
        if base is None:
            base = self.get_view(required=False)
        if full:
            base = None
        if base is not None and (monitor is None or monitor == base["monitor"]):
            region = None if base["full"] else [base["rx"], base["ry"], base["rw"], base["rh"]]
            shot, view = self.shoot(base["monitor"], region, base.get("max_side"), wait or {})
        else:
            shot, view = self.shoot(monitor, None, None, wait or {})
        return [{"type": "text", "text": self.describe(shot, view, "After the action:")}, self.image_block(shot)]

    # ------------------------------------------------------------------ steps
    def build_step(self, action, a, outer):
        """Translate one user-level action into a daemon step. Returns (step, monitor, summary)."""
        ctx = {"view": a.get("view", outer.get("view")), "monitor": a.get("monitor", outer.get("monitor"))}
        if action in ("click", "move"):
            if a.get("x") is None or a.get("y") is None:
                raise ToolError(f"{action} needs x and y")
            mon, px, py = self.to_monitor(ctx, a["x"], a["y"])
            step = {"op": action, "monitor": mon, "x": px, "y": py}
            if action == "click":
                step.update(button=a.get("button", "left"), count=int(a.get("count", 1)), mods=a.get("modifiers"))
                what = {1: "clicked", 2: "double-clicked", 3: "triple-clicked"}.get(step["count"], "clicked")
                summary = f"{what} {step['button']} at ({a['x']:g}, {a['y']:g})"
                if a.get("modifiers"):
                    summary += f" holding {a['modifiers']}"
            else:
                glide = max(0, min(int(a.get("duration_ms") or 0), 30000))
                if glide:
                    step.update(smooth=True, duration_ms=glide)
                summary = f"moved pointer to ({a['x']:g}, {a['y']:g})" + (f" in {glide} ms" if glide else "")
            return step, mon, summary
        if action == "drag":
            for k in ("x", "y", "to_x", "to_y"):
                if a.get(k) is None:
                    raise ToolError("drag needs x, y, to_x and to_y")
            mon, x0, y0 = self.to_monitor(ctx, a["x"], a["y"])
            mon2, x1, y1 = self.to_monitor(ctx, a["to_x"], a["to_y"])
            step = {
                "op": "drag",
                "monitor": mon,
                "path": [[x0, y0], [x1, y1]],
                "button": a.get("button", "left"),
                "duration_ms": int(a.get("duration_ms", 500)),
                "mods": a.get("modifiers"),
            }
            return step, mon, f"dragged ({a['x']:g}, {a['y']:g}) -> ({a['to_x']:g}, {a['to_y']:g})"
        if action == "scroll":
            direction = a.get("direction")
            if direction not in ("up", "down", "left", "right"):
                raise ToolError("scroll needs direction: up, down, left or right")
            n = int(a.get("amount", 3))
            step = {
                "op": "scroll",
                "dx": {"left": -n, "right": n}.get(direction, 0),
                "dy": {"up": -n, "down": n}.get(direction, 0),
                "mods": a.get("modifiers"),
            }
            mon = None
            if a.get("x") is not None and a.get("y") is not None:
                mon, px, py = self.to_monitor(ctx, a["x"], a["y"])
                step.update(monitor=mon, x=px, y=py)
            return step, mon, f"scrolled {direction} {n}"
        if action == "type":
            text = a.get("text")
            if not isinstance(text, str):
                raise ToolError("type needs text")
            if a.get("enter"):
                text += "\n"
            step = {
                "op": "type",
                "text": text,
                "paste": bool(a.get("paste")),
                "paste_keys": a.get("paste_keys") or "ctrl+v",
            }
            return step, None, f"typed {len(text)} characters"
        if action == "key":
            if not a.get("keys"):
                raise ToolError("key needs keys")
            step = {"op": "key", "keys": a["keys"], "repeat": int(a.get("repeat", 1))}
            return step, None, f"pressed {a['keys']}" + (f" x{step['repeat']}" if step["repeat"] > 1 else "")
        if action == "wait":
            return {"op": "wait", "ms": int(a.get("ms", 500))}, None, f"waited {int(a.get('ms', 500))} ms"
        raise ToolError(f"unknown action {action!r}")

    def run_steps(self, pairs, args):
        steps = [p[0] for p in pairs]
        res = self.daemon.call("actions", steps=steps)
        notes = []
        for (step, _mon, summary), r in zip(pairs, res.get("results", [])):
            if step["op"] == "type" and r.get("pasted"):
                summary += f" ({r['pasted']} via clipboard paste)"
            notes.append(summary)
        mon = next((p[1] for p in reversed(pairs) if p[1] is not None), None)
        content = [{"type": "text", "text": "OK: " + "; ".join(notes) + "."}]
        content += self.after_shot(args, mon, default=any(s["op"] != "wait" for s in steps))
        return content

    # ------------------------------------------------------------------ tools
    def call_tool(self, name, args):
        try:
            handler = getattr(self, "tool_" + str(name), None)
            if HEADLESS and name in DESKTOP_TOOLS:
                raise ToolError(
                    f"{name}: this machine has no desktop (headless), so there is nothing to see or "
                    "drive; work in the shell"
                )
            if handler is None:
                raise ToolError(f"unknown tool {name!r}")
            content = handler(args)
            is_error = False
        except (ToolError, DaemonError, DaemonUnavailable) as e:
            content, is_error = [{"type": "text", "text": f"Error: {e}"}], True
        except (KeyError, TypeError, ValueError) as e:
            content, is_error = [{"type": "text", "text": f"Error: bad arguments ({type(e).__name__}: {e})"}], True
        if name != "perf":
            try:
                ch = self.daemon.call("perf", kind="changes")
                if ch and ch.get("text"):
                    content.append({"type": "text", "text": ch["text"]})
            except Exception:
                pass
        return {"content": content, "isError": is_error}

    def tool_screenshot(self, a):
        wait = None
        if a.get("wait_ms"):
            wait = {"settle_ms": int(a["wait_ms"]), "max_ms": int(a["wait_ms"]) + self.cfg["stable_max_ms"]}
        max_side = a.get("max_side")
        if a.get("region"):
            x, y, w, h = [float(v) for v in a["region"]]
            if a.get("view") == "screen":
                mon, region = a.get("monitor", 0), [x, y, w, h]
            else:
                v = self.get_view(a.get("view"))
                mon = v["monitor"]
                region = [v["rx"] + x * v["sx"], v["ry"] + y * v["sy"], w * v["sx"], h * v["sy"]]
            shot, view = self.shoot(mon, region, max_side, wait)
            return [{"type": "text", "text": self.describe(shot, view)}, self.image_block(shot)]
        monitor = a.get("monitor")
        if isinstance(monitor, str) and monitor.lower() == "all":
            n = len(self.daemon.call("monitors"))
            content = []
            for idx in reversed(range(n)):  # monitor 0 last, so it becomes the default view
                shot, view = self.shoot(idx, None, max_side, wait)
                content[0:0] = [{"type": "text", "text": self.describe(shot, view)}, self.image_block(shot)]
            return content
        if monitor is None and a.get("view") not in (None, "", "screen"):
            monitor = self.get_view(a["view"])["monitor"]
        shot, view = self.shoot(monitor, None, max_side, wait)
        return [{"type": "text", "text": self.describe(shot, view)}, self.image_block(shot)]

    def _single(self, action, a):
        return self.run_steps([self.build_step(action, a, a)], a)

    def tool_click(self, a):
        return self._single("click", a)

    def tool_move(self, a):
        return self._single("move", a)

    def tool_drag(self, a):
        return self._single("drag", a)

    def tool_scroll(self, a):
        return self._single("scroll", a)

    def tool_type(self, a):
        return self._single("type", a)

    def tool_key(self, a):
        return self._single("key", a)

    def tool_actions(self, a):
        steps = a.get("steps")
        if not isinstance(steps, list) or not steps:
            raise ToolError("steps must be a non-empty array")
        pairs = []
        for i, s in enumerate(steps):
            if not isinstance(s, dict):
                raise ToolError(f"step {i + 1} must be an object")
            try:
                pairs.append(self.build_step(s.get("action"), s, a))
            except ToolError as e:
                raise ToolError(f"step {i + 1}: {e}") from None
        return self.run_steps(pairs, a)

    def tool_clipboard(self, a):
        if a.get("action") == "set":
            if not isinstance(a.get("text"), str):
                raise ToolError("clipboard set needs text")
            r = self.daemon.call("clipboard_set", text=a["text"])
            return [
                {
                    "type": "text",
                    "text": f"Clipboard set ({r['bytes']} bytes). It stays available while "
                    f"pcctl's desktop session is open (up to {r['held_for_s']} s idle).",
                }
            ]
        got = self.daemon.call("clipboard_get")
        if "text" in got:
            text = got["text"]
            if len(text) > 100_000:
                text = text[:100_000] + f"\n[... truncated, {len(got['text'])} characters in total]"
            return [{"type": "text", "text": text if text else "(clipboard holds an empty text)"}]
        if "image" in got:
            return [
                {"type": "text", "text": f"Clipboard holds an image ({got['mime']})."},
                {"type": "image", "data": got["image"], "mimeType": got["mime"]},
            ]
        return [
            {
                "type": "text",
                "text": "Clipboard is empty"
                + (f" (unsupported types: {', '.join(got.get('mimes') or [])})" if got.get("mimes") else "")
                + ".",
            }
        ]

    def tool_windows(self, a):
        action = a.get("action") or "list"
        if action == "list":
            r = self.daemon.call("windows", action="list")
            return [{"type": "text", "text": format_windows(r["windows"], r.get("state"))}]
        params = {k: a[k] for k in ("id", "match", "x", "y", "width", "height") if a.get(k) is not None}
        r = self.daemon.call("windows", action=action, **params)
        w = r.get("window") or {}
        content = [
            {
                "type": "text",
                "text": f"{'OK' if r.get('ok') else 'Not applied'}: {action} -> "
                + format_windows([w]).splitlines()[-1]
                + (f"\nNote: {r['note']}." if r.get("note") else ""),
            }
        ]
        # A window action changes the layout: show the whole monitor, not the framing of an older zoom.
        mon = w.get("monitor") if action != "close" else None
        if mon is None:
            last = self.get_view(required=False)
            mon = last["monitor"] if last else 0
        content += self.after_shot(a, mon, full=True)
        return content

    def tool_record(self, a):
        action = a.get("action")
        if action == "start":
            r = self.daemon.call(
                "record",
                action="start",
                **{
                    k: a[k] for k in ("monitor", "seconds", "fps", "max_side", "path", "format") if a.get(k) is not None
                },
            )
            return [
                {
                    "type": "text",
                    "text": f"Recording {r['id']} started: monitor {r['monitor']} ({r['connector']}) as "
                    f"{r['width']}x{r['height']} at up to {r['fps']} fps, {r.get('codec') or 'video'} -> "
                    f"{r['path']}\nIt is running in the "
                    f"background and stops by itself after {r['limit_s']:g} s; call record with action=stop "
                    "when you are done (add frames=N to see stills of it).",
                }
            ]
        if action == "stop":
            n = max(0, min(int(a.get("frames") or 0), 12))
            r = self.daemon.call("record", action="stop", id=a.get("id"), frames=n, max_side=a.get("max_side"))
            return [{"type": "text", "text": format_recording(r)}] + self._stills(r.get("stills"))
        if action == "frames":
            n = max(1, min(int(a.get("frames") or 6), 12))
            r = self.daemon.call(
                "record", action="frames", id=a.get("id"), path=a.get("path"), frames=n, max_side=a.get("max_side")
            )
            return self._stills(r)
        if action in (None, "status"):
            r = self.daemon.call("record", action="status")
            lines = [format_recording(x) for x in r["active"]] or ["Nothing is being recorded."]
            if r["finished"]:
                lines += ["Recent recordings:"] + ["  " + format_recording(x) for x in r["finished"][-5:]]
            return [{"type": "text", "text": "\n".join(lines) + f"\nNew recordings go to {r['directory']}."}]
        raise ToolError("action must be start, stop, status or frames")

    def _stills(self, r):
        if not r:
            return []
        content = [
            {"type": "text", "text": f"{len(r['frames'])} still(s) of {r['path']} ({r['duration']:g} s), in order:"}
        ]
        for f in r["frames"]:
            content += [
                {"type": "text", "text": f"at {f['t']:g} s:"},
                {"type": "image", "data": f["data"], "mimeType": "image/jpeg"},
            ]
        return content

    def tool_perf(self, a):
        detail = a.get("detail") or "now"
        if detail == "now":
            r = self.daemon.call("perf", kind="snapshot", top=int(a.get("top", 5)))
            return [{"type": "text", "text": r.get("text") or json.dumps(r["snapshot"])}]
        if detail == "history":
            r = self.daemon.call("perf", kind="history", seconds=int(a.get("seconds", 300)), points=30)
            return [{"type": "text", "text": format_history(r)}]
        r = self.daemon.call("perf", kind="events")
        ev = r.get("events") or []
        if not ev:
            return [{"type": "text", "text": "No substantial performance changes recorded since the daemon started."}]
        import time

        return [
            {
                "type": "text",
                "text": "\n".join(
                    f"{time.strftime('%H:%M:%S', time.localtime(e['ts']))} {e['text']}" for e in ev[-30:]
                ),
            }
        ]


LOOK_ALWAYS = (
    "Every action returns a fresh screenshot taken after the screen settled, so you always see the "
    "result; pass `screenshot:false` when you do not need it, or use `actions` to run several steps and "
    "get one final image."
)
LOOK_ON_REQUEST = (
    "An action answers with one line of text: pass `screenshot:true` to it (or call `screenshot`) "
    "when you need to see the result. Pictures are slow for your model, so look when it matters, "
    "not after every step; `actions` runs several steps in one call."
)


def for_client(what, cfg, environ=None):
    """The instructions or the tool list as this client should read them: one that gets no screenshot after its
    actions unless it asks (see `feedback_default`) is told so."""
    if feedback_default(cfg, environ):
        return what
    text = json.dumps(what, ensure_ascii=False)
    for old, new in (
        (LOOK_ALWAYS, LOOK_ON_REQUEST),
        (
            SHOT["description"],
            "Return a screenshot after the action (default false: ask for it when you need to see the result).",
        ),
    ):
        text = text.replace(json.dumps(old, ensure_ascii=False)[1:-1], json.dumps(new, ensure_ascii=False)[1:-1])
    return json.loads(text)


def feedback_default(cfg, environ=None):
    """Whether an input tool returns a screenshot when the call does not say. The configuration decides, and
    PCCTL_FEEDBACK_SCREENSHOT=0|1 in the environment of this MCP server overrides it for one client: an agent
    whose model reads pictures slowly gets them only when it asks (`screenshot: true`, or the screenshot tool)."""
    env = (os.environ if environ is None else environ).get("PCCTL_FEEDBACK_SCREENSHOT", "").strip().lower()
    if env in ("0", "false", "no", "off"):
        return False
    if env in ("1", "true", "yes", "on"):
        return True
    return bool(cfg.get("feedback_screenshot", True))


def format_recording(r):
    if r.get("active"):
        return (
            f"Recording {r['id']} is running: monitor {r['monitor']}, {r['seconds']:g} s so far of at most "
            f"{r['limit_s']:g} s, {r['frames']} frames, {r['bytes'] / 1e6:.1f} MB -> {r['path']}"
        )
    why = r.get("reason") or "stopped"
    text = (
        f"Recording {r['id']} {'had already ended' if r.get('already_stopped') else 'ended'} ({why}): "
        f"{r['seconds']:g} s of monitor {r['monitor']}, {r['width']}x{r['height']}, {r['frames']} frames, "
        f"{r['bytes'] / 1e6:.1f} MB -> {r['path']}"
    )
    return text + (f"\nError: {r['error']}" if r.get("error") else "")


def format_windows(wins, state=None):
    if not wins:
        return "No windows are open."
    lines = ["id | title | app | monitor | workspace | x,y WxH | state"]
    for w in wins:
        flags = [f for f in ("focused", "minimized", "maximized", "fullscreen", "above") if w.get(f)]
        title = str(w.get("title") or "")
        if len(title) > 70:
            title = title[:67] + "..."
        lines.append(
            f"{w.get('id')} | {title} | {w.get('wm_class') or w.get('app_id') or '?'} | "
            f"{w.get('monitor')} | {'all' if w.get('workspace') == -1 else w.get('workspace')} | "
            f"{w.get('x')},{w.get('y')} {w.get('width')}x{w.get('height')} | "
            f"{' '.join(flags) or '-'}"
        )
    if state:
        ws = state.get("workspace") or {}
        lay = state.get("layout") or {}
        lines.append(
            f"(top of stack first; workspace {ws.get('index')} of {ws.get('count')}; keyboard layout "
            f"{lay.get('id') or lay.get('short_name')}; pointer at desktop {state.get('pointer')})"
        )
    return "\n".join(lines)


def format_history(h):
    ts = h.get("ts") or []
    if not ts:
        return "No history yet."
    out = [f"{len(ts)} points, one every {h.get('interval_s', '?')} s (oldest first):"]
    for key, label in (
        ("cpu_pct", "CPU %"),
        ("mem_used_mb", "RAM used MB"),
        ("gpu_util_pct", "GPU %"),
        ("vram_used_mb", "VRAM used MB"),
        ("cpu_temp_c", "CPU °C"),
        ("gpu_temp_c", "GPU °C"),
    ):
        vals = [v for v in (h.get(key) or []) if v is not None]
        if not vals:
            continue
        series = " ".join("-" if v is None else f"{v:.0f}" for v in h[key])
        out.append(f"{label}: min {min(vals):.0f} avg {sum(vals) / len(vals):.0f} max {max(vals):.0f} | {series}")
    return "\n".join(out)


def main():
    return Server().run()
