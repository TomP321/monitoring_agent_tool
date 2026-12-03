"""MCP tool schemas and descriptions."""

from collections.abc import Iterable

from .models import Wire
from .schema_values import FrozenList, definition, wire


def schema(props: Wire, required: Iterable[str] = ()) -> Wire:
    """Construct the legacy MCP argument schema."""
    return {"type": "object", "properties": props, "required": list(required), "additionalProperties": False}


SHOT_DESCRIPTION = "Return a screenshot after the action (default true)."


def records() -> list[Wire]:
    """Create the legacy advertised schema records."""
    VIEW = {
        "type": "string",
        "description": "View id the coordinates refer to (default: the latest screenshot). "
        'Use "screen" for raw pixels of `monitor`.',
    }
    MONITOR: Wire = {
        "type": ["integer", "string"],
        "description": "Monitor index (0 = primary) or connector name. Leave it out to work on the monitor the "
        "user set aside for agents (normally the second one, so the primary stays theirs): "
        "name another one only when the task is there.",
    }
    SHOT = {"type": "boolean", "description": SHOT_DESCRIPTION}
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

    return [
        {
            "name": "screenshot",
            "description": "Capture the screen (or one monitor / a zoomed region) and return it as an image. "
            "The result names a view id; coordinates passed to other tools are pixels of that image. "
            "Use `region` (in coordinates of the current view) to zoom into an area at full resolution.",
            "inputSchema": schema(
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
            "inputSchema": schema(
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
            "inputSchema": schema(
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
            "inputSchema": schema(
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
            "inputSchema": schema(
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
            "inputSchema": schema(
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
            "inputSchema": schema(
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
            "inputSchema": schema(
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
            "inputSchema": schema(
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
            "inputSchema": schema(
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
            "inputSchema": schema(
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
            "inputSchema": schema(
                {
                    "detail": {"type": "string", "enum": ["now", "history", "events"]},
                    "seconds": {"type": "integer", "description": "History window (default 300)."},
                    "top": {"type": "integer", "description": "Processes per ranking (default 5)."},
                }
            ),
            "annotations": {"title": "Performance", "readOnlyHint": True},
        },
    ]


TOOL_DEFINITIONS = tuple(definition(record) for record in records())
TOOLS = FrozenList(wire(tool) for tool in TOOL_DEFINITIONS)
DESKTOP_TOOLS = frozenset(tool.name for tool in TOOL_DEFINITIONS if tool.name != "perf")
