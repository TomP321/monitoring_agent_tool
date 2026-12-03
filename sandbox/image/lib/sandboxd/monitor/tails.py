import json
import os
import time
from pathlib import Path
from typing import BinaryIO

from ..common import atomic_json
from .usage import Reports


class Tail:
    """Copies what is appended to a file of the sandbox into daily files of the store. The file being
    rotated is normal; the file getting shorter, or vanishing while it had content, is recorded as an event."""

    def __init__(self, monitor: Reports, name: str, path: str | Path, store: str | Path | None = None) -> None:
        self.monitor = monitor
        self.name, self.path = name, Path(path)
        self.dir = Path(store or monitor.config.store) / name
        self.dir.mkdir(exist_ok=True, parents=True)
        self.f: BinaryIO | None = None
        self.ino: int | None = None
        self.pos = 0
        self.partial = b""
        self.lines = 0
        self.last: float | None = None
        self.resume()

    def resume(self) -> None:
        """After a restart: go on from where the copy stopped, when the source is still the same file."""
        try:
            with (self.dir / ".position").open(encoding="utf-8") as f:
                saved = json.load(f)
            st = self.path.stat()
            if saved["ino"] == st.st_ino and saved["pos"] <= st.st_size:
                self.f = self.path.open("rb")
                self.ino, self.pos = st.st_ino, saved["pos"]
                self.f.seek(self.pos)
        except (OSError, ValueError, KeyError):
            pass

    def save(self) -> None:
        atomic_json(self.dir / ".position", {"ino": self.ino, "pos": self.pos})

    def write(self, data: bytes) -> None:
        lines = (self.partial + data).split(b"\n")
        self.partial = lines.pop()
        if not lines:
            return
        with (self.dir / time.strftime(f"{self.name}-%Y%m%d.jsonl")).open("ab") as out:
            out.write(b"\n".join(lines) + b"\n")
        self.lines += len(lines)
        self.last = time.time()

    def poll(self) -> None:
        if self.f is not None:
            data = self.f.read()
            if data:
                self.pos += len(data)
                self.write(data)
            try:
                size = os.fstat(self.f.fileno()).st_size
            except OSError:
                size = self.pos
            if size < self.pos:  # same file, shorter than what was already copied
                self.monitor.event("source_truncated", source=self.name, copied_bytes=self.pos, size_now=size)
                self.f.seek(0)
                self.pos, self.partial = 0, b""
        try:
            st = self.path.stat()
        except OSError:
            st = None
        if st is None:
            if self.f is not None and self.pos > 0 and not self.path.with_name(self.path.name + ".1").exists():
                self.monitor.event(
                    "source_removed", source=self.name, copied_bytes=self.pos
                )  # not a rotation: it is gone
            if self.f is not None:
                self.f.close()
                self.f = self.ino = None
                self.pos = 0
            return
        if self.f is None or st.st_ino != self.ino:  # first time, or rotated / replaced: take the new file
            if self.f is not None:
                self.f.close()
            try:
                self.f = self.path.open("rb")
            except OSError:
                self.f = None
                return
            self.ino, self.pos, self.partial = os.fstat(self.f.fileno()).st_ino, 0, b""
        self.save()
