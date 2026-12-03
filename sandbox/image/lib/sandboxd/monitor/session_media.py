import json
import subprocess
import time
from pathlib import Path

from .config import (
    PLAYER,
    VIDEO_EXT,
)
from .context import say
from .models import VideoState
from .usage import Reports


def probe_duration(path: str) -> float | None:
    try:
        r = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
            capture_output=True,
            text=True,
            timeout=60,
        )
        return float(r.stdout.strip())
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def terminal(d: str, store: str, tid: str) -> None:
    """The task's terminal recordings into the session's terminal/: each message's .cast, the whole task as
    plain text (<task>.txt) and as a page that plays it in a browser (<task>.html)."""
    folder = str(Path(store) / "videos" / "terminal")
    try:
        names = sorted(
            (
                n
                for n in [entry.name for entry in Path(folder).iterdir()]
                if n.startswith(tid + "-turn") and n.endswith(".cast")
            ),
            key=lambda n: int(__import__("re").sub(r"\D", "", n[len(tid) + 5 :]) or 0),
        )
    except OSError:
        return
    if not names:
        return
    out = str(Path(d) / "terminal")
    Path(out).mkdir(exist_ok=True, parents=True)
    ansi = __import__("re").compile(r"\x1b\[[0-9;?]*[A-Za-z]")
    text, casts = [], []
    for n in names:
        with (Path(folder) / n).open(encoding="utf-8", errors="replace") as f:
            raw = f.read()
        with (Path(out) / n).open("w", encoding="utf-8") as f:
            f.write(raw)
        casts.append((n, raw))
        body = []
        for line in raw.splitlines()[1:]:
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if isinstance(ev, list) and len(ev) == 3 and ev[1] == "o":
                body.append(ev[2])
        text.append(ansi.sub("", "".join(body)).replace("\r\n", "\n"))
    with (Path(out) / f"{tid}.txt").open("w", encoding="utf-8") as f:
        f.write("\n".join(text))
    players = "".join(f'<h2>{n[:-5]}</h2><div class="p" data-i="{i}"></div>\n' for i, (n, _r) in enumerate(casts))
    data = json.dumps([r for _n, r in casts]).replace("</", "<\\/")
    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Task {tid}</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<link rel="stylesheet" href="{PLAYER}.css">
<style>body{{font-family:system-ui,sans-serif;margin:16px;background:#111;color:#ddd}}h1,h2{{font-weight:600}}
h2{{font-size:15px;color:#aaa}}.p{{margin-bottom:28px}}</style></head><body>
<h1>Task {tid}</h1><p>The agent's work as it happened, one player per message (the same text is in {tid}.txt).</p>
{players}<script src="{PLAYER}.min.js"></script><script>
const casts = {data};
document.querySelectorAll(".p").forEach(el => AsciinemaPlayer.create({{data: casts[+el.dataset.i]}}, el,
  {{fit: "width", idleTimeLimit: 2, speed: 2, theme: "monokai"}}));
</script></body></html>
"""
    with (Path(out) / f"{tid}.html").open("w", encoding="utf-8") as f:
        f.write(page)


def video(
    monitor: Reports,
    d: str,
    begin: float,
    end: float,
    store: str | None = None,
    home: str | None = None,
    name: str = "screen.mp4",
) -> VideoState:
    """screen.mp4 from the continuous recording's segments; "pending" while the segment covering the end
    is still being written (it becomes readable when it closes), "none" without a recording. A task's
    container: its store and home, and the video's own name."""
    folder = str(Path(store or monitor.config.store) / "videos" / "watch")
    segs = []
    try:
        names = sorted(
            n
            for n in [entry.name for entry in Path(folder).iterdir()]
            if n.startswith("watch-") and n.endswith(VIDEO_EXT)
        )
    except OSError:
        names = []
    for i, n in enumerate(names):
        try:
            t0 = time.mktime(time.strptime(n[6:21], "%Y%m%d-%H%M%S"))
        except ValueError:
            continue
        segs.append((t0, str(Path(folder) / n), i == len(names) - 1))
    if not segs:
        return VideoState.NONE
    use = []
    for k, (t0, path, newest) in enumerate(segs):
        t1 = segs[k + 1][0] if k + 1 < len(segs) else None
        if t0 > end or (t1 is not None and t1 < begin):
            continue
        if newest:
            src = str(Path(home or monitor.config.src) / "Videos" / "pcctl" / "watch" / Path(path).name)
            if Path(src).exists() and time.time() - Path(src).stat().st_mtime < 30:
                return VideoState.PENDING  # still being recorded
        dur = probe_duration(path)
        if dur is None:
            return VideoState.PENDING  # not copied completely yet: try again later
        use.append((t0, path, dur))
    if not use:
        return VideoState.NONE
    lst = str(Path(d) / f".{name}.txt")
    with Path(lst).open("w", encoding="utf-8") as f:
        for t0, path, dur in use:
            f.write(f"file '{path}'\n")
            if begin > t0:
                f.write(f"inpoint {begin - t0:.2f}\n")
            if end < t0 + dur:
                f.write(f"outpoint {max(end - t0, 0.5):.2f}\n")
    (Path(d) / "video").mkdir(exist_ok=True, parents=True)
    out = str(Path(d) / "video" / name)
    r = subprocess.run(
        [
            "ffmpeg",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            lst,
            "-c",
            "copy",
            "-movflags",
            "+faststart",
            out + ".part.mp4",
        ],
        capture_output=True,
        text=True,
        timeout=600,
    )
    Path(lst).unlink()
    if r.returncode != 0:
        say(f"sessions: ffmpeg: {r.stderr.strip()[-300:]}")
        return VideoState.PENDING
    Path(out + ".part.mp4").replace(out)
    return VideoState.DONE
