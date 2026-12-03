"""CLI request values and JSON rendering."""

import argparse
import json
import os
from typing import Any, cast

from ..client import Client


class CliError(Exception):
    """A command could not complete."""


def output(value: object) -> None:
    """Print JSON in the legacy CLI format."""
    print(json.dumps(value, indent=2, ensure_ascii=False))


def request(client: Client, method: str, **params: object) -> Any:  # noqa: ANN401 - JSON values are dynamically typed
    """Return the daemon JSON response."""
    return client.call(method, **params)


def monitor(args: argparse.Namespace) -> int | str | None:
    """Resolve a monitor number or connector."""
    m = getattr(args, "monitor", None)
    return int(m) if isinstance(m, str) and m.lstrip("-").isdigit() else cast(str | None, m)


def target(args: argparse.Namespace, x: float, y: float) -> dict[str, object]:
    """Build coordinate parameters."""
    d: dict[str, object] = {"x": x, "y": y}
    if getattr(args, "glob", False):
        d["global"] = True
    else:
        d["monitor"] = monitor(args)
    return d


def absolute_path(path: str) -> str:
    """Normalize a path lexically without resolving symlinks."""
    return os.path.abspath(path)  # noqa: PTH100 - preserve lexical path semantics
