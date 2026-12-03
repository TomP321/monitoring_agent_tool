"""Continuous recording supervisor."""

from __future__ import annotations

import contextlib
import time
from pathlib import Path

from .configuration import RecorderConfig as Config
from .pcctl_api import recorder_client


def say(msg: str) -> None:
    """Write a service log message."""
    print(msg, flush=True)


def prune(config: Config) -> None:
    """Delete old recording segments over the budget."""
    try:
        files = sorted(config.dir.iterdir(), key=lambda path: path.stat().st_mtime)
    except OSError:
        return
    total = 0
    for f in files:
        try:
            if f.is_file():
                total += f.stat().st_size
        except OSError as error:
            say(f"cannot stat recording {f}: {error}")
    for f in files[:-1]:
        if total <= config.keep:
            break
        try:
            total -= f.stat().st_size
            f.unlink()
        except OSError:
            pass


def serve(config: Config) -> None:
    """Run the service with the supplied state."""
    client = recorder_client(config.pcctl_root)
    if not config.enabled:
        say("continuous recording is switched off (SANDBOX_WATCH=0)")
        while True:
            time.sleep(3600)
    config.dir.mkdir(exist_ok=True, parents=True)
    daemon = client.Client("sandbox-recorder", autostart=False, timeout=30)
    say(
        f"recording the screen continuously: {config.segment} s segments, up to {config.fps} fps, {config.format} -> {config.dir}"
    )
    failures = 0
    while True:
        config.dir.mkdir(exist_ok=True, parents=True)
        prune(config)
        path = str(config.dir / (time.strftime("watch-%Y%m%d-%H%M%S.") + config.format))
        try:
            rec = daemon.call(
                "record",
                action="start",
                watch=True,
                seconds=config.segment,
                fps=config.fps,
                max_side=config.max_side or None,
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
        deadline = time.monotonic() + config.segment + 30
        while time.monotonic() < deadline:
            time.sleep(2)
            try:
                active = daemon.call("record", action="status")["active"]
            except (client.DaemonError, client.DaemonUnavailable, OSError):
                break  # the daemon went away: the segment ended with it
            if not any(r["id"] == rec["id"] for r in active):
                break
            if not Path(rec["path"]).exists():
                say(f"{rec['path']} was removed while recording: starting a new segment")
                with contextlib.suppress(client.DaemonError, client.DaemonUnavailable, OSError):
                    daemon.call("record", action="stop", id=rec["id"], watch=True)
                break


def main() -> None:
    """Run the command."""
    serve(Config.from_env())
