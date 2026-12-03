"""Recording inventory and metadata derived from the activity journal."""

import contextlib
import os
import time
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from . import journal

type Wire = dict[str, Any]
type Notes = dict[str, Wire]

EXTENSIONS = (".mp4", ".webm", ".mkv", ".m4v", ".mov")


def default_directory(cfg: Mapping[str, object]) -> str:
    """Where recordings go when the daemon cannot be asked (it knows the localised Videos folder)."""
    if cfg.get("record_dir"):
        return os.path.expanduser(str(cfg["record_dir"]))  # noqa: PTH111 - retain unknown-user and path spelling behavior
    return str(Path.home() / "Videos" / "pcctl")


def is_record(entry: object) -> bool:
    """Check whether a journal entry describes a recording."""
    return isinstance(entry, dict) and entry.get("op") == "record" and isinstance(entry.get("d"), dict)


def notes(entries: Iterable[Wire], known: Notes | None = None) -> Notes:
    """Merge recording metadata from new journal entries."""
    known = {} if known is None else known
    for e in entries:
        if not is_record(e) or not e["d"].get("path"):
            continue
        d, path = e["d"], str(e["d"]["path"])
        if d.get("action") == "start" and not e.get("err"):
            known[path] = {
                "t": e.get("t"),
                "who": journal.who(e),
                "agent": e.get("agent") or "manual",
                "cwd": e.get("cwd"),
                "monitor": d.get("monitor"),
                "size": d.get("size"),
                "codec": d.get("codec"),
                "fps": d.get("fps"),
            }
        elif d.get("action") == "stop" and d.get("seconds") is not None:
            note = known.setdefault(
                path,
                {
                    "who": journal.who(e),
                    "agent": e.get("agent") or "manual",
                    "cwd": e.get("cwd"),
                    "monitor": d.get("monitor"),
                },
            )
            note.update(seconds=d.get("seconds"), frames=d.get("frames"), reason=d.get("reason"))
            if note.get("t") is None and isinstance(e.get("t"), (int, float)):
                note["t"] = e["t"] - float(d["seconds"])
    return known


def library(directory: str | Path, known: Notes | None = None, active: Iterable[str] = ()) -> list[Wire]:
    """List existing recordings and their journal metadata, newest first."""
    known = known or {}
    paths: set[str] = set()
    with contextlib.suppress(OSError):
        paths.update(
            os.path.join(directory, path.name)  # noqa: PTH118 - preserve path spelling
            for path in Path(directory).iterdir()
            if path.name.lower().endswith(EXTENSIONS)
        )
    paths.update(p for p in known if p.lower().endswith(EXTENSIONS))
    active_paths = set(active)
    out: list[Wire] = []
    for path in paths:
        try:
            st = Path(path).stat()
        except OSError:
            continue  # deleted since it was recorded
        if not Path(path).is_file() or (st.st_size == 0 and path not in active_paths):
            continue
        note = known.get(path) or {}
        seconds = note.get("seconds")
        started = note.get("t")
        if not isinstance(started, (int, float)):
            started = st.st_mtime - (seconds or 0)
        out.append(
            {
                "path": path,
                "name": Path(path).name,
                "t": started,
                "seconds": seconds,
                "bytes": st.st_size,
                "who": note.get("who") or "",
                "agent": note.get("agent") or "",
                "cwd": note.get("cwd"),
                "monitor": note.get("monitor"),
                "size": note.get("size"),
                "codec": note.get("codec"),
                "reason": note.get("reason"),
                "active": path in active_paths,
            }
        )
    out.sort(key=lambda v: (-v["t"], v["path"]))
    return out


def clock(seconds: float | str | None) -> str:
    """Format recording duration."""
    if seconds is None:
        return ""
    seconds = max(0, round(float(seconds)))
    hours, rest = divmod(seconds, 3600)
    return f"{hours}:{rest // 60:02}:{rest % 60:02}" if hours else f"{rest // 60}:{rest % 60:02}"


def megabytes(size: float | str | None) -> str:
    """Format a byte count in decimal units."""
    size = float(size or 0)
    return f"{size / 1e9:.2f} GB" if size >= 1e9 else f"{size / 1e6:.1f} MB" if size >= 1e5 else f"{size / 1e3:.0f} kB"


def facts(video: Wire) -> list[str]:
    """The technical line of a recording: monitor, picture size, codec, duration, file size."""
    size = video.get("size") or []
    return [
        f"monitor {video['monitor']}" if video.get("monitor") is not None else "",
        f"{size[0]}×{size[1]}" if len(size) == 2 and size[0] else "",
        str(video.get("codec") or os.path.splitext(video["name"])[1].lstrip(".")),  # noqa: PTH122 - preserve splitext semantics
        clock(video.get("seconds")),
        megabytes(video.get("bytes")),
    ]


def format_library(videos: list[Wire], *, color: bool = False) -> str:
    """`pcctl record list`."""
    if not videos:
        return "No recordings."

    def paint(code: str, text: str) -> str:
        return f"\033[{code}m{text}\033[0m" if color else text

    lines = []
    for v in videos:
        stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(v["t"]))
        who = (v["who"] or "?").ljust(13)
        state = paint("1;31", "  ● recording") if v["active"] else ""
        lines.append(
            f"{paint('2', stamp)}  {paint(journal.COLORS.get(v['agent'], journal.COLORS['other']), who)}  "
            f"{journal.short_path(v['path'])}{state}"
        )
        lines.append(paint("2", "    " + " · ".join(filter(None, facts(v)))))
    return "\n".join(lines)
