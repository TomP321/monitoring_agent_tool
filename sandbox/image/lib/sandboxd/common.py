"""Shared boundaries for the image's JSON records and file formats."""

import json
import os
from collections.abc import Iterable, Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

# External JSON documents are open-ended (including legacy and vendor-specific fields).
# Keep that flexibility at the I/O boundary; internal records have their own types.
type Document = dict[str, Any]


def documents(lines: Iterable[str | bytes]) -> Iterator[Document]:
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
    """Commit a JSON document with the historic .tmp name and formatting.

    The caller is responsible for creating the parent and for serializing concurrent writes.
    """
    tmp = path.with_name(path.name + ".tmp")
    if mode is None:
        f = tmp.open("w", encoding="utf-8")
    else:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
        f = os.fdopen(fd, "w", encoding="utf-8")
    with f:
        json.dump(doc, f, indent=indent, ensure_ascii=ascii)
        if newline:
            f.write("\n")
    tmp.replace(path)


def iso_timestamp(stamp: object) -> float:
    return datetime.fromisoformat(str(stamp).replace("Z", "+00:00")).timestamp()


def size(text: object) -> int:
    text = str(text or "").strip().lower()
    if not text or text == "0":
        return 0
    mult = {"k": 1 << 10, "m": 1 << 20, "g": 1 << 30, "t": 1 << 40}
    if text[-1] == "b":
        text = text[:-1]
    if text[-1] in mult:
        return int(float(text[:-1]) * mult[text[-1]])
    return int(float(text))
