"""Recording subcommands and frame output."""

import argparse
import base64
import os
import sys
import time
from pathlib import Path

from ..client import Client
from ..configuration import Configuration
from .common import absolute_path, monitor, output, request


def record(c: Client, args: argparse.Namespace, settings: Configuration) -> int:
    """Execute the recording command."""
    if args.action == "start":
        info = request(
            c,
            "record",
            action="start",
            monitor=monitor(args),
            fps=args.fps,
            seconds=args.seconds,
            max_side=args.max_side,
            path=absolute_path(args.output) if args.output else None,
            format=args.format,
        )
        if not args.wait:
            output(info)
            return 0
        print(f"recording {info['id']} -> {info['path']} (Ctrl+C to stop)", file=sys.stderr)
        try:
            while any(r["id"] == info["id"] for r in request(c, "record", action="status")["active"]):
                time.sleep(0.25)
        except KeyboardInterrupt:
            pass
        output(request(c, "record", action="stop", id=info["id"]))
    elif args.action == "stop":
        output(request(c, "record", action="stop", id=args.target))
    elif args.action == "status":
        output(request(c, "record", action="status"))
    elif args.action == "list":
        from .. import journal, videos

        status = request(c, "record", action="status")
        found = videos.library(
            status["directory"],
            videos.notes(journal.collect(keep=videos.is_record)),
            [r["path"] for r in status["active"]],
        )
        print(videos.format_library(found, color=sys.stdout.isatty() and not os.environ.get("NO_COLOR")))
    else:
        target = args.target
        is_file = bool(target) and Path(target).exists()
        r = request(
            c,
            "record",
            action="frames",
            frames=args.frames or 6,
            max_side=args.max_side,
            path=absolute_path(target) if is_file else None,
            id=None if is_file else target,
        )
        folder = args.output or str(settings.runtime_dir / f"frames-{time.strftime('%H%M%S')}-{os.getpid()}")
        Path(folder).mkdir(parents=True, mode=0o700, exist_ok=True)
        for i, f in enumerate(r["frames"], 1):
            name = os.path.join(folder, f"frame-{i:02d}-{f['t']:07.2f}s.jpg")  # noqa: PTH118 - retain textual output path
            with Path(name).open("wb") as fh:
                fh.write(base64.b64decode(f["data"]))
            print(name)
    return 0
