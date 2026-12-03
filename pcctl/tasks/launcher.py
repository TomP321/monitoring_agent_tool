"""HTTP client of the sandbox launcher."""

import json
import urllib.error
import urllib.request
from pathlib import Path
from typing import cast

from . import configuration
from .models import TaskError, Wire


def launcher(
    method: str,
    path: str,
    body: Wire | None = None,
    timeout: float = 240,
    *,
    settings: configuration.TaskConfiguration | None = None,
) -> Wire:
    """A call to the sandbox's launcher; TaskError with its reason when it refuses or cannot be reached."""
    settings = settings or configuration.read()
    try:
        with Path(settings.launcher_token_file).open(encoding="utf-8") as f:
            token = f.read().strip()
    except OSError as e:
        raise TaskError(f"the launcher's token cannot be read ({settings.launcher_token_file}: {e.strerror})") from None
    req = urllib.request.Request(
        settings.launcher_url.rstrip("/") + path,
        json.dumps(body).encode() if body is not None else None,
        {"Authorization": "Bearer " + token, "Content-Type": "application/json"},
        method=method,
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return cast(Wire, json.loads(r.read() or b"{}"))
    except urllib.error.HTTPError as e:
        try:
            why = json.loads(e.read()).get("error")
        except ValueError:
            why = e.reason
        raise TaskError(f"the task's container could not be started: {why}") from None
    except (OSError, ValueError) as e:
        raise TaskError(f"the launcher does not answer ({e})") from None
