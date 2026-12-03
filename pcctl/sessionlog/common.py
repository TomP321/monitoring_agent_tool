"""Session record format primitives."""

import re
import time
from pathlib import Path
from typing import Any

type Wire = dict[str, Any]

TEXT_KEEP = 200_000


def stamp(t: float | None = None) -> str:
    """Format a timestamp in the record's historical local format."""
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t if t is not None else time.time()))


def flat(path: object) -> str:
    """Flatten path components into a session attachment filename."""
    path = str(path or "file")
    home = str(Path.home())
    if path.startswith(home + "/"):
        path = path[len(home) + 1 :]
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", path.strip("/")) or "file"
    return name[-120:]
