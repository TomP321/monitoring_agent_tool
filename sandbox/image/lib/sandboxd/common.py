"""Shared I/O primitives."""

import json
import os
from collections.abc import Iterable, Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

type Document = dict[str, Any]


def documents(lines: Iterable[str | bytes]) -> Iterator[Document]:
    """Yield valid JSON documents from lines."""
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue  # a partially written or damaged line must not stop the reader
        if isinstance(entry, dict):
            yield entry


def atomic_json(
    path: Path,
    doc: object,
    *,
    indent: int | None = None,
    ascii: bool = True,
    newline: bool = False,
    mode: int | None = None,
) -> None:
    """Replace a JSON file atomically."""
    temporary_path = path.with_name(path.name + ".tmp")
    if mode is None:
        f = temporary_path.open("w", encoding="utf-8")
    else:
        fd = os.open(temporary_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
        f = os.fdopen(fd, "w", encoding="utf-8")
    with f:
        json.dump(doc, f, indent=indent, ensure_ascii=ascii)
        if newline:
            f.write("\n")
    temporary_path.replace(path)


def iso_timestamp(stamp: object) -> float:
    """Parse an ISO timestamp."""
    return datetime.fromisoformat(str(stamp).replace("Z", "+00:00")).timestamp()


def size(text: object) -> int:
    """Parse a human-readable byte size."""
    text = str(text or "").strip().lower()
    if not text or text == "0":
        return 0
    mult = {"k": 1 << 10, "m": 1 << 20, "g": 1 << 30, "t": 1 << 40}
    if text[-1] == "b":
        text = text[:-1]
    if text[-1] in mult:
        return int(float(text[:-1]) * mult[text[-1]])
    return int(float(text))
