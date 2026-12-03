"""Recording directory and filename selection."""

from __future__ import annotations

import os
import time
from importlib import import_module
from pathlib import Path
from typing import TYPE_CHECKING

from ..desktop import DesktopError, Monitor
from .encoders import FORMATS, format_of

if TYPE_CHECKING:
    from .state import Recorder


def absolute_path(path: object) -> str:
    """Normalize a path without dereferencing symlinks."""
    return os.path.abspath(os.path.expanduser(str(path)))  # noqa: PTH100, PTH111 - preserve lexical normalization


def directory(recorder: Recorder) -> str:
    """Return the configured video directory."""
    d = recorder.cfg.get("record_dir")
    if d:
        return os.path.expanduser(str(d))  # noqa: PTH111 - retain configured directory spelling
    GLib = import_module("gi.repository.GLib")
    videos = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_VIDEOS)
    return str(Path(videos or (Path.home() / "Videos")) / "pcctl")


def recording_path(recorder: Recorder, path: str | None, monitor: Monitor, fmt: str = "webm") -> str:
    """Choose an unused output filename."""
    ext = FORMATS[fmt][0]
    if path:
        path = absolute_path(path)
        if format_of(path) is None:
            path += ext
        if Path(path).exists():
            raise DesktopError(f"{path} already exists; choose another name")
        if not Path(path).parent.is_dir():
            raise DesktopError(f"the folder {Path(path).parent} does not exist")
        return path
    folder = directory(recorder)
    Path(folder).mkdir(parents=True, exist_ok=True)
    base = os.path.join(folder, f"screen-{time.strftime('%Y%m%d-%H%M%S')}-m{monitor.index}")  # noqa: PTH118 - preserve configured relative path spelling
    path, i = base + ext, 1
    while Path(path).exists():
        i += 1
        path = f"{base}-{i}{ext}"
    return path
