"""Video mirroring and retention."""

import os
import shutil
import time
from dataclasses import dataclass
from pathlib import Path

from .configuration import (
    SILENT_AFTER,
    STABLE_AFTER,
    VIDEO_EXT,
)
from .context import Monitor, event, say


@dataclass(init=False)
class Videos:
    """Video copy state for one machine."""

    monitor: Monitor
    src: Path
    dst: Path
    seen: dict[str, tuple[int, int, float, bool]]
    alive: bool | None
    main: bool

    def __init__(
        self, monitor: Monitor, home: str | Path | None = None, store: str | Path | None = None, *, main: bool = True
    ) -> None:
        self.monitor = monitor
        self.src = Path(home or monitor.config.src) / "Videos/pcctl"
        self.dst = Path(store or monitor.config.store) / "videos"
        self.dst.mkdir(exist_ok=True, parents=True)
        self.seen: dict[str, tuple[int, int, float, bool]] = {}
        self.alive: bool | None = None
        self.main = main


def scan_videos(state: Videos) -> dict[str, tuple[int, int]]:
    """Find video files and their current metadata."""
    found = {}
    for root, unused_dirs, names in os.walk(state.src):
        for n in names:
            if n.lower().endswith(VIDEO_EXT):
                p = Path(root) / n
                try:
                    st = p.stat()
                except OSError:
                    continue
                found[os.path.relpath(p, state.src)] = (st.st_size, st.st_mtime_ns)
    return found


def poll_videos(state: Videos) -> None:
    """Mirror new or changed recordings."""
    now = time.time()
    found = scan_videos(state)
    newest_watch = max(
        (m / 1e9 for rel, (unused_size, m) in found.items() if rel.startswith("watch" + os.sep)), default=None
    )
    for rel, (size, mtime) in found.items():
        old = state.seen.get(rel)
        if old and old[0] == size and old[1] == mtime:
            if not old[3] and now - mtime / 1e9 > STABLE_AFTER:
                state.seen[rel] = (size, mtime, old[2], True)
            continue
        if old and now - old[2] < 10 and now - mtime / 1e9 < 10:
            continue
        target = state.dst / rel
        if old and old[3]:
            ext = target.suffix
            base = str(target.with_suffix(""))
            kept = f"{base}.before-{time.strftime('%Y%m%d-%H%M%S')}{ext}"
            try:
                target.replace(kept)
                event(state.monitor, "video_changed_after_complete", file=rel, kept_as=os.path.relpath(kept, state.dst))
            except OSError:
                pass
        try:
            target.parent.mkdir(exist_ok=True, parents=True)
            part = target.with_name(target.name + ".part")
            shutil.copyfile(state.src / rel, part)
            part.replace(target)
            state.seen[rel] = (size, mtime, now, False)
        except OSError as e:
            say(f"cannot copy {rel}: {e}")
    for rel in [r for r in state.seen if r not in found]:
        old = state.seen.pop(rel)
        if not old[3]:
            event(state.monitor, "video_removed_while_recording", file=rel)
    alive = newest_watch is not None and now - newest_watch < SILENT_AFTER
    if not state.main or state.monitor.config.headless:
        with state.monitor.state_lock:
            if state.main:
                state.monitor.status["videos"] = len(found)
        return
    if state.alive is not None and alive != state.alive:
        event(
            state.monitor,
            "screen_recording_resumed" if alive else "screen_recording_silent",
            last_frame=time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(newest_watch)) if newest_watch else None,
        )
    state.alive = alive
    with state.monitor.state_lock:
        state.monitor.status["recording"] = {"alive": alive, "last_frame": newest_watch}
        state.monitor.status["videos"] = len(found)


def prune_videos(state: Videos) -> None:
    """Prune recordings over the storage budget."""
    files = []
    for root, unused_dirs, names in os.walk(state.dst):
        for n in names:
            p = Path(root) / n
            try:
                st = p.stat()
                files.append((st.st_mtime, st.st_size, p))
            except OSError:
                pass
    total = sum(f[1] for f in files)
    for unused_modified, size, p in sorted(files):
        if total <= state.monitor.config.keep:
            break
        try:
            p.unlink()
            total -= size
            event(state.monitor, "old_video_deleted_for_space", file=os.path.relpath(p, state.dst))
        except OSError:
            pass
