"""Daemon request context and error types."""

import sys
import threading
import time
from typing import Any

type Wire = dict[str, Any]


class UserError(Exception):
    """Caller mistake, reported as a plain message."""


class RequestContext(threading.local):
    """Per-client request context used for journaling."""

    agent: Wire | None = None
    client: str | None = None
    peer: int | None = None
    req: int = 0
    failed: bool = False


def log(msg: str) -> None:
    """Write a timestamped daemon log line."""
    sys.stderr.write(f"{time.strftime('%H:%M:%S')} {msg}\n")
    sys.stderr.flush()
