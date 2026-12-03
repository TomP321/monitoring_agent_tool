"""Journal record categories and shared formatting primitives."""

from enum import StrEnum
from pathlib import Path
from types import MappingProxyType
from typing import Any

from .. import configuration as config

type Entry = dict[str, Any]
type Detail = dict[str, Any]


def default_path() -> str:
    """Return the configured journal file path."""
    return str(Path(config.STATE_DIR) / "activity.jsonl")


OBSERVE_OPS = ("screenshot", "clipboard_get", "windows", "read", "search", "web")
LIFECYCLE_OPS = ("prompt", "turn_end", "session_start", "session_end", "waiting")
HOOK_OPS = ("shell", "edit", "read", "search", "web", "subagent", "tool", *LIFECYCLE_OPS)
CATEGORIES = ("desktop", "shell", "file", "look", "agent", "other")
KEYBOARD_OPS = ("key", "type", "keydown", "keyup")
POINTER_OPS = ("click", "drag", "scroll", "mousedown", "mouseup")
TEXT_LIMIT = 500


class Category(StrEnum):
    """Classify an entry by its broad kind."""

    DESKTOP = "desktop"
    SHELL = "shell"
    FILE = "file"
    LOOK = "look"
    AGENT = "agent"
    OTHER = "other"


def clip(text: object, limit: int = TEXT_LIMIT) -> str:
    """Clip text to the limit, retaining a truncation mark."""
    text = str(text)
    return text if len(text) <= limit else text[:limit] + "…"


def category(e: Entry | str) -> str:
    """Classify an entry by its broad kind."""
    op = e.get("op") if isinstance(e, dict) else e
    if op in OBSERVE_OPS:
        return Category.LOOK.value
    if op == "shell":
        return Category.SHELL.value
    if op == "edit":
        return Category.FILE.value
    if op in LIFECYCLE_OPS:
        return Category.AGENT.value
    if op in HOOK_OPS:
        return Category.OTHER.value
    return Category.DESKTOP.value


def short_path(path: object, home: str | None = None) -> str:
    """Abbreviate paths under the home directory."""
    path = str(path or "")
    home = home or str(Path.home())
    return "~" + path[len(home) :] if path == home or path.startswith(home + "/") else path


def who(e: Entry) -> str:
    """Short label of who did it: the agent key (`claude:4821`), or `manual` for a command nobody's agent ran."""
    return str(e.get("key") or e.get("agent") or "manual")


COLORS = MappingProxyType({"claude": "38;5;209", "codex": "38;5;246", "other": "38;5;75", "manual": "38;5;150"})
