"""MCP instruction strings and feedback selection."""

import json
import os
from collections.abc import Mapping
from typing import Any, cast

from .definitions import SHOT_DESCRIPTION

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


HEADLESS_INSTRUCTIONS = """\
`pc` is running on a machine without a desktop (a headless sandbox): there is no screen, mouse or keyboard, so \
there are no screenshot, input, window or recording tools. `perf` reports CPU, RAM, GPU, VRAM, temperatures \
and the top processes; when load, memory or temperatures change substantially a "PERF CHANGE" note is appended \
to tool results. Work in the shell; programs with a window have no display here, use their batch modes \
(`blender -b --python`, `freecadcmd`, `soffice --headless --convert-to`, `firefox --headless --screenshot`)."""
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


def for_client[T](what: T, cfg: Mapping[str, Any], environ: Mapping[str, str] | None = None) -> T:
    """Adapt instructions or tool schemas to the requested feedback mode."""
    if feedback_default(cfg, environ):
        return what
    text = json.dumps(what, ensure_ascii=False)
    for old, new in (
        (LOOK_ALWAYS, LOOK_ON_REQUEST),
        (
            SHOT_DESCRIPTION,
            "Return a screenshot after the action (default false: ask for it when you need to see the result).",
        ),
    ):
        text = text.replace(json.dumps(old, ensure_ascii=False)[1:-1], json.dumps(new, ensure_ascii=False)[1:-1])
    return cast(T, json.loads(text))


def feedback_default(cfg: Mapping[str, Any], environ: Mapping[str, str] | None = None) -> bool:
    """Decide whether tools return a screenshot by default."""
    env = (os.environ if environ is None else environ).get("PCCTL_FEEDBACK_SCREENSHOT", "").strip().lower()
    if env in ("0", "false", "no", "off"):
        return False
    if env in ("1", "true", "yes", "on"):
        return True
    return bool(cfg.get("feedback_screenshot", True))
