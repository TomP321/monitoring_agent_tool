"""Task output file inventory and MCP content."""

import base64
import contextlib
import mimetypes
import os
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

from .models import Wire

type FileRecord = tuple[str, str, int]

INLINE_FILE = 8 * 1024 * 1024
INLINE_TOTAL = 24 * 1024 * 1024
TEXT_TYPES = (
    "application/json",
    "application/xml",
    "application/x-yaml",
    "application/javascript",
    "application/x-sh",
    "application/sql",
    "image/svg+xml",
)
TEXT_EXT = (
    ".txt",
    ".md",
    ".csv",
    ".tsv",
    ".json",
    ".xml",
    ".yaml",
    ".yml",
    ".py",
    ".js",
    ".ts",
    ".sh",
    ".scad",
    ".html",
    ".css",
    ".log",
    ".ini",
    ".toml",
    ".svg",
    ".obj",
    ".gcode",
)


@dataclass(frozen=True, slots=True)
class OutputFile:
    """One file returned to the task requester."""

    relative: str
    path: Path
    size: int


def find_files(d: str | Path) -> list[OutputFile]:
    """Find the files produced by the task, in name order."""
    out = Path(d) / "out"
    found: list[OutputFile] = []
    for folder, unused_dirs, names in os.walk(out):
        for name in sorted(names):
            path = Path(folder) / name
            with contextlib.suppress(OSError):
                found.append(OutputFile(os.path.relpath(path, out), path, path.stat().st_size))
    return sorted(found, key=lambda file: (file.relative, str(file.path), file.size))


def out_files(d: str | Path) -> list[FileRecord]:
    """Return the historical file inventory tuples."""
    return [(file.relative, str(file.path), file.size) for file in find_files(d)]


def is_text(path: str, mime: str) -> bool:
    """Check whether a file can be returned as text."""
    return mime.startswith("text/") or mime in TEXT_TYPES or path.lower().endswith(TEXT_EXT)


def file_blocks(files: Iterable[FileRecord], link: Callable[[str], str], *, inline: bool = True) -> list[Wire]:
    """Encode files as inline content or links to larger files."""
    blocks: list[Wire] = []
    used = 0
    for rel, path, size in files:
        file = OutputFile(rel, Path(path), size)
        mime = mimetypes.guess_type(path)[0] or "application/octet-stream"
        uri = link(path)
        if inline and size <= INLINE_FILE and used + size <= INLINE_TOTAL:
            data = file.path.read_bytes()
            used += size
            if mime in ("image/png", "image/jpeg", "image/webp", "image/gif"):
                blocks.append({"type": "image", "data": base64.b64encode(data).decode(), "mimeType": mime})
            if is_text(path, mime):
                try:
                    blocks.append(
                        {"type": "resource", "resource": {"uri": uri, "mimeType": mime, "text": data.decode("utf-8")}}
                    )
                    continue
                except UnicodeDecodeError:
                    pass
            blocks.append(
                {
                    "type": "resource",
                    "resource": {"uri": uri, "mimeType": mime, "blob": base64.b64encode(data).decode()},
                }
            )
        else:
            blocks.append({"type": "resource_link", "uri": uri, "name": rel, "mimeType": mime, "size": size})
    return blocks


def human(n: float) -> str:
    """Format the byte count in binary units."""
    for unit in ("bytes", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "bytes" else f"{n:.1f} {unit}"
        n /= 1024
    raise AssertionError("unreachable byte size")
