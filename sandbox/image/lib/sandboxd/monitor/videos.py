import os
import shutil
import time
from pathlib import Path

from .config import (
    SILENT_AFTER,
    STABLE_AFTER,
    VIDEO_EXT,
)
from .context import say
from .usage import Reports


class Videos:
    """Copies the video files of the sandbox. A file that is still growing is copied again as it grows; one
    that changes after it was complete is kept under both versions."""

    def __init__(
        self, monitor: Reports, home: str | Path | None = None, store: str | Path | None = None, main: bool = True
    ) -> None:
        self.monitor = monitor
        self.src = Path(home or monitor.config.src) / "Videos/pcctl"
        self.dst = Path(store or monitor.config.store) / "videos"
        self.dst.mkdir(exist_ok=True, parents=True)
        self.seen: dict[str, tuple[int, int, float, bool]] = {}  # relative path -> (size, mtime_ns, copied at, final)
        self.alive: bool | None = None
        self.main = main  # the sandbox's own screen (a task's container: False)

    def scan(self) -> dict[str, tuple[int, int]]:
        found = {}
        for root, _dirs, names in os.walk(self.src):
            for n in names:
                if n.lower().endswith(VIDEO_EXT):
                    p = Path(root) / n
                    try:
                        st = p.stat()
                    except OSError:
                        continue
                    found[os.path.relpath(p, self.src)] = (st.st_size, st.st_mtime_ns)
        return found

    def poll(self) -> None:
        now = time.time()
        found = self.scan()
        newest_watch = max(
            (m / 1e9 for rel, (_s, m) in found.items() if rel.startswith("watch" + os.sep)), default=None
        )
        for rel, (size, mtime) in found.items():
            old = self.seen.get(rel)
            if old and old[0] == size and old[1] == mtime:
                if not old[3] and now - mtime / 1e9 > STABLE_AFTER:
                    self.seen[rel] = (size, mtime, old[2], True)
                continue
            if old and now - old[2] < 10 and now - mtime / 1e9 < 10:
                continue  # still growing: not more often than every 10 seconds
            target = self.dst / rel
            if old and old[3]:  # complete, and now different: keep what we had
                ext = target.suffix
                base = str(target.with_suffix(""))
                kept = f"{base}.before-{time.strftime('%Y%m%d-%H%M%S')}{ext}"
                try:
                    target.replace(kept)
                    self.monitor.event(
                        "video_changed_after_complete", file=rel, kept_as=os.path.relpath(kept, self.dst)
                    )
                except OSError:
                    pass
            try:
                target.parent.mkdir(exist_ok=True, parents=True)
                part = target.with_name(target.name + ".part")
                shutil.copyfile(self.src / rel, part)
                part.replace(target)
                self.seen[rel] = (size, mtime, now, False)
            except OSError as e:
                say(f"cannot copy {rel}: {e}")
        for rel in [r for r in self.seen if r not in found]:
            old = self.seen.pop(rel)
            if not old[3]:  # removed while it was being written
                self.monitor.event("video_removed_while_recording", file=rel)
        alive = newest_watch is not None and now - newest_watch < SILENT_AFTER
        if not self.main or self.monitor.config.headless:
            with self.monitor.state_lock:
                if self.main:
                    self.monitor.status["videos"] = len(found)
            return
        if self.alive is not None and alive != self.alive:
            self.monitor.event(
                "screen_recording_resumed" if alive else "screen_recording_silent",
                last_frame=time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(newest_watch)) if newest_watch else None,
            )
        self.alive = alive
        with self.monitor.state_lock:
            self.monitor.status["recording"] = {"alive": alive, "last_frame": newest_watch}
            self.monitor.status["videos"] = len(found)

    def prune(self) -> None:
        files = []
        for root, _dirs, names in os.walk(self.dst):
            for n in names:
                p = Path(root) / n
                try:
                    st = p.stat()
                    files.append((st.st_mtime, st.st_size, p))
                except OSError:
                    pass
        total = sum(f[1] for f in files)
        for _m, size, p in sorted(files):
            if total <= self.monitor.config.keep:
                break
            try:
                p.unlink()
                total -= size
                self.monitor.event("old_video_deleted_for_space", file=os.path.relpath(p, self.dst))
            except OSError:
                pass
