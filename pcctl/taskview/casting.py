"""Asciicast terminal recording."""

import json
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO
from typing import cast as typing_cast

from .following import follow

CAST_COLS, CAST_ROWS = 120, 40


@dataclass(init=False, slots=True)
class CastWriter:
    """stdout as an asciicast v2 file: every write becomes one output event with its time."""

    f: TextIO
    t0: float
    encoding: str

    def __init__(self, path: str | Path, title: str) -> None:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.f = Path(path).open("w", encoding="utf-8")  # noqa: SIM115 - closed after following the turn
        self.t0 = time.monotonic()
        self.f.write(
            json.dumps(
                {
                    "version": 2,
                    "width": CAST_COLS,
                    "height": CAST_ROWS,
                    "timestamp": int(time.time()),
                    "title": title,
                    "env": {"TERM": "xterm-256color"},
                }
            )
            + "\n"
        )
        self.f.flush()
        self.encoding = "utf-8"

    def write(self, text: str) -> int:
        """Write one timestamped output event."""
        if text:
            self.f.write(
                json.dumps([round(time.monotonic() - self.t0, 3), "o", text.replace("\n", "\r\n")], ensure_ascii=False)
                + "\n"
            )
        return len(text)

    def flush(self) -> None:
        """Flush the cast file."""
        self.f.flush()

    def isatty(self) -> bool:
        """Report terminal capabilities to the view."""
        return True


def cast_path(d: str | Path, n: int) -> str:
    """Return the standard recording path for a task turn."""
    folder_name = os.path.basename(os.path.normpath(d))  # noqa: PTH119 - preserve the original name for dot paths
    return str(Path.home() / "Videos" / "pcctl" / "terminal" / f"{folder_name}-turn{n}.cast")


def cast(d: str | Path, n: int, path: str | Path) -> int:
    """Follow turn n into a terminal recording instead of a terminal."""
    folder_name = os.path.basename(os.path.normpath(d))  # noqa: PTH119 - preserve legacy cast titles
    w = CastWriter(path, f"{folder_name} · message {n}")
    dimensions = {name: os.environ.get(name) for name in ("COLUMNS", "LINES")}
    os.environ["COLUMNS"], os.environ["LINES"] = str(CAST_COLS), str(CAST_ROWS)
    real, sys.stdout = sys.stdout, typing_cast(TextIO, w)
    try:
        return follow(d, n, 0)
    finally:
        sys.stdout = real
        for name, value in dimensions.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        w.f.close()
