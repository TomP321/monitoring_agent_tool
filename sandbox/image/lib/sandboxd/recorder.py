"""The sandbox records its own screen all the time, in segments, whether or not an agent asks for a video.

It is a client of pcctld like any other, but its recordings are of the "watch" kind: they do not stop an agent
from making its own recording, and an agent's `record stop` does not end them. Segments go to
~/Videos/pcctl/watch/; the monitor container copies them out of the agent's reach (see sandbox-monitor).

    SANDBOX_WATCH            1      0 = no continuous recording
    SANDBOX_WATCH_SEGMENT_S  300    length of a segment
    SANDBOX_WATCH_FPS        12     frames per second at most (a still screen costs next to nothing)
    SANDBOX_WATCH_MAX_SIDE   1280   longest side of the video, 0 = the monitor's resolution
    SANDBOX_WATCH_FORMAT     mp4    mp4 or webm
    SANDBOX_WATCH_KEEP_GB    10     oldest segments are deleted beyond this (the monitor keeps its own copies)
"""

from __future__ import annotations

import contextlib
import os
import time
from dataclasses import dataclass
from pathlib import Path

from .pcctl_api import recorder_client


@dataclass(frozen=True, slots=True)
class Config:
    home: Path
    dir: Path
    segment: int
    fps: int
    max_side: int
    format: str
    keep: float

    enabled: bool

    pcctl_root: str = "/opt/pcctl"

    @classmethod
    def from_env(cls) -> Config:
        env = dict(os.environ)
        home = Path("~").expanduser()
        dir = home / "Videos/pcctl/watch"
        segment = max(30, int(env.get("SANDBOX_WATCH_SEGMENT_S") or 300))
        fps = int(env.get("SANDBOX_WATCH_FPS") or 12)
        max_side = int(env.get("SANDBOX_WATCH_MAX_SIDE") or 1280)
        format = (env.get("SANDBOX_WATCH_FORMAT") or "mp4").lower()
        keep = float(env.get("SANDBOX_WATCH_KEEP_GB") or 10) * 1e9
        return cls(
            home=home,
            dir=dir,
            segment=segment,
            fps=fps,
            max_side=max_side,
            format=format,
            keep=keep,
            enabled=(env.get("SANDBOX_WATCH") or "1").strip().lower() not in ("0", "false", "no", "off"),
            pcctl_root=env.get("PCCTL_ROOT") or "/opt/pcctl",
        )


def say(msg: str) -> None:
    print(msg, flush=True)


class Recorder:
    def __init__(self, config: Config) -> None:
        self.config = config

    def prune(self) -> None:
        try:
            files = sorted(self.config.dir.iterdir(), key=lambda path: path.stat().st_mtime)
        except OSError:
            return
        total = sum(f.stat().st_size for f in files if f.is_file())
        for f in files[:-1]:
            if total <= self.config.keep:
                break
            try:
                total -= f.stat().st_size
                f.unlink()
            except OSError:
                pass

    def main(self) -> None:
        client = recorder_client(self.config.pcctl_root)
        if not self.config.enabled:
            say("continuous recording is switched off (SANDBOX_WATCH=0)")
            while True:
                time.sleep(3600)
        self.config.dir.mkdir(exist_ok=True, parents=True)
        daemon = client.Client("sandbox-recorder", autostart=False, timeout=30)
        say(
            f"recording the screen continuously: {self.config.segment} s segments, up to {self.config.fps} fps, {self.config.format} -> {self.config.dir}"
        )
        failures = 0
        while True:
            self.config.dir.mkdir(exist_ok=True, parents=True)  # every time: the folder may have been removed meanwhile
            self.prune()
            path = str(self.config.dir / (time.strftime("watch-%Y%m%d-%H%M%S.") + self.config.format))
            try:
                rec = daemon.call(
                    "record",
                    action="start",
                    watch=True,
                    seconds=self.config.segment,
                    fps=self.config.fps,
                    max_side=self.config.max_side or None,
                    path=path,
                )
            except (client.DaemonError, client.DaemonUnavailable, OSError) as e:
                failures += 1
                if failures in (1, 10) or failures % 100 == 0:
                    say(f"cannot record ({e}); trying again")
                time.sleep(min(2 * failures, 15))
                continue
            if failures:
                say("recording again")
            failures = 0
            deadline = time.monotonic() + self.config.segment + 30
            while time.monotonic() < deadline:
                time.sleep(2)
                try:
                    active = daemon.call("record", action="status")["active"]
                except (client.DaemonError, client.DaemonUnavailable, OSError):
                    break  # the daemon went away: the segment ended with it
                if not any(r["id"] == rec["id"] for r in active):
                    break
                if not Path(rec["path"]).exists():  # removed under our feet: nothing visible is being
                    say(f"{rec['path']} was removed while recording: starting a new segment")  # recorded any more
                    with contextlib.suppress(client.DaemonError, client.DaemonUnavailable, OSError):
                        daemon.call("record", action="stop", id=rec["id"], watch=True)
                    break


def main() -> None:
    Recorder(Config.from_env()).main()
