"""The recordings that exist on disk, with what the activity journal knows about each: who recorded it (which
agent session), when, which monitor, for how long. `pcctl record list` prints them, the panel shows and plays
them. Standard library only.
"""

import os
import time

from . import journal

EXTENSIONS = (".mp4", ".webm", ".mkv", ".m4v", ".mov")


def default_directory(cfg):
    """Where recordings go when the daemon cannot be asked (it knows the localised Videos folder)."""
    if cfg.get("record_dir"):
        return os.path.expanduser(str(cfg["record_dir"]))
    return os.path.join(os.path.expanduser("~"), "Videos", "pcctl")


def is_record(entry):
    return isinstance(entry, dict) and entry.get("op") == "record" and isinstance(entry.get("d"), dict)


def notes(entries, known=None):
    """What the journal says about each recorded file: {path: {...}}. Later entries complete or replace
    earlier ones; pass the previous result as `known` to add new entries to it."""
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


def library(directory, known=None, active=()):
    """Recordings that exist now, newest first. Every video file in `directory`, plus the files the journal
    knows about elsewhere; `active` = paths still being written."""
    known = known or {}
    paths = set()
    try:
        paths.update(
            os.path.join(directory, name) for name in os.listdir(directory) if name.lower().endswith(EXTENSIONS)
        )
    except OSError:
        pass
    paths.update(p for p in known if p.lower().endswith(EXTENSIONS))
    active, out = set(active), []
    for path in paths:
        try:
            st = os.stat(path)
        except OSError:
            continue  # deleted since it was recorded
        if not os.path.isfile(path) or (st.st_size == 0 and path not in active):
            continue
        note = known.get(path) or {}
        seconds = note.get("seconds")
        started = note.get("t")
        if not isinstance(started, (int, float)):
            started = st.st_mtime - (seconds or 0)
        out.append(
            {
                "path": path,
                "name": os.path.basename(path),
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
                "active": path in active,
            }
        )
    out.sort(key=lambda v: (-v["t"], v["path"]))
    return out


def clock(seconds):
    if seconds is None:
        return ""
    seconds = max(0, int(round(float(seconds))))
    hours, rest = divmod(seconds, 3600)
    return f"{hours}:{rest // 60:02}:{rest % 60:02}" if hours else f"{rest // 60}:{rest % 60:02}"


def megabytes(size):
    size = float(size or 0)
    return f"{size / 1e9:.2f} GB" if size >= 1e9 else f"{size / 1e6:.1f} MB" if size >= 1e5 else f"{size / 1e3:.0f} kB"


def facts(video):
    """The technical line of a recording: monitor, picture size, codec, duration, file size."""
    size = video.get("size") or []
    return [
        f"monitor {video['monitor']}" if video.get("monitor") is not None else "",
        f"{size[0]}×{size[1]}" if len(size) == 2 and size[0] else "",
        str(video.get("codec") or os.path.splitext(video["name"])[1].lstrip(".")),
        clock(video.get("seconds")),
        megabytes(video.get("bytes")),
    ]


def format_library(videos, color=False):
    """`pcctl record list`."""
    if not videos:
        return "No recordings."
    paint = (lambda code, s: f"\033[{code}m{s}\033[0m") if color else (lambda code, s: s)
    lines = []
    for v in videos:
        stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(v["t"]))
        who = (v["who"] or "?").ljust(13)
        state = paint("1;31", "  ● recording") if v["active"] else ""
        lines.append(
            f"{paint('2', stamp)}  {paint(journal._COLORS.get(v['agent'], journal._COLORS['other']), who)}  "
            f"{journal.short_path(v['path'])}{state}"
        )
        lines.append(paint("2", "    " + " · ".join(filter(None, facts(v)))))
    return "\n".join(lines)
