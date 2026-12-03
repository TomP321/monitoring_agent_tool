"""Task folder and input storage."""

import base64
import json
from collections.abc import Iterable
from pathlib import Path
from typing import cast

from . import configuration
from .models import ID_RE, TaskError, Wire


def safe_name(name: object) -> str:
    """A file name sent by a client, kept inside in/: sub-folders allowed, nothing that climbs out."""
    parts = [p for p in str(name or "").replace("\\", "/").split("/") if p not in ("", ".", "..")]
    if not parts:
        raise TaskError("a file needs a name")
    return str(Path(*parts))


def task_dir(tid: str | None, *, settings: configuration.TaskConfiguration | None = None) -> str:
    """Resolve an existing task id."""
    if not ID_RE.match(str(tid or "")):
        raise TaskError(f"no such task: {tid!r} (ids look like t-20261130-153000-ab12)")
    assert tid is not None
    d = str((settings or configuration.read()).root / tid)
    if not (Path(d) / "task.json").is_file():
        raise TaskError(f"no such task: {tid}")
    return d


def process_start(pid: int) -> int | None:
    """Read the process start time in clock ticks since boot."""
    try:
        record = Path(f"/proc/{pid}/stat").read_bytes()
        end = record.rfind(b")")
        if end < 0:
            return None
        return int(record[end + 2 :].split()[19])
    except (OSError, ValueError, IndexError):
        return None


def load(d: str | Path) -> Wire:
    """Read the task metadata document."""
    with (Path(d) / "task.json").open(encoding="utf-8") as f:
        return cast(Wire, json.load(f))


def save(d: str | Path, meta: Wire) -> None:
    """Atomically replace the metadata document."""
    tmp = Path(d) / "task.json.tmp"
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(meta, f, indent=1, ensure_ascii=False)
    tmp.replace(Path(d) / "task.json")


def store_files(d: str | Path, files: Iterable[object] | None) -> list[str]:
    """Write the files of a message into in/; returns their names."""
    names = []
    for item in files or []:
        if not isinstance(item, dict):
            raise TaskError("each file is {name, content} or {name, content_base64}")
        rel = safe_name(item.get("name"))
        if item.get("content_base64") is not None:
            try:
                data = base64.b64decode(item["content_base64"], validate=True)
            except ValueError:
                raise TaskError(f"{rel}: content_base64 is not valid base64") from None
        elif isinstance(item.get("content"), str):
            data = item["content"].encode()
        else:
            raise TaskError(f"{rel}: give content or content_base64")
        path = Path(d) / "in" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("wb") as f:
            f.write(data)
        names.append(rel)
    return names
