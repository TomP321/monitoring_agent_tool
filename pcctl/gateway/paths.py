"""Remote path and session environment transformations."""

import os
import re
from pathlib import Path

from .configuration import OUTPUT_LIMIT


def session_env() -> dict[str, str]:
    """Refresh the subprocess environment from the supervised desktop session."""
    env = dict(os.environ)
    path = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}") / "sandbox.env"
    try:
        with path.open(encoding="utf-8") as f:
            for line in f:
                m = re.fullmatch(r"export ([A-Za-z_][A-Za-z0-9_]*)='(.*)'", line.rstrip("\n"))
                if m:
                    env[m.group(1)] = m.group(2).replace("'\\''", "'")
    except OSError:
        pass
    return env


def clip_output(text: str, limit: int = OUTPUT_LIMIT) -> str:
    """Limit returned command output, preserving both ends."""
    if len(text) <= limit:
        return text
    head, tail = limit // 3, limit - limit // 3
    return f"{text[:head]}\n[... {len(text) - limit} characters left out ...]\n{text[-tail:]}"


def url_path(path: str, *, home: str | None = None) -> str:
    """Where the gateway serves a file: /files/home/... below the home directory, /files/root/... elsewhere."""
    from urllib.parse import quote

    home = home or str(Path.home())

    if path == home or path.startswith(home + "/"):
        return "/files/home" + quote(path[len(home) :])
    return "/files/root" + quote(path)


def from_url(rest: str, *, home: str | None = None) -> str | None:
    """The file named by what follows /files/ in a URL, or None when it is neither home/... nor root/..."""
    home = home or str(Path.home())
    space, unused_separator, tail = rest.partition("/")
    if space == "home":
        return os.path.normpath(str(Path(home) / tail.lstrip("/")))
    if space == "root":
        return os.path.normpath("/" + tail)
    return None


def resolve(path: object, *, home: str | None = None) -> str:
    """Absolute path of a file named by a client: absolute, `~/…`, or relative to the home directory."""
    home = home or str(Path.home())
    path = os.path.expanduser(str(path or ""))  # noqa: PTH111 - retain unknown-user behavior
    if not path.startswith("/"):
        path = str(Path(home) / path)
    return os.path.normpath(path)
