"""Client-backed commands and output."""

import argparse
import base64
import contextlib
import json
import os
import sys
import time
from pathlib import Path

from .. import configuration
from ..client import Client, DaemonError, DaemonUnavailable
from ..configuration import Configuration
from .common import CliError, absolute_path, monitor, output, request, target
from .recording import record


def run(cmd: str, args: argparse.Namespace, settings: Configuration) -> int:
    """Send a command to the daemon and render its result."""
    c = Client("cli", autostart=cmd != "stop")
    if cmd not in ("overlay", "status", "stop", "agents"):
        from .. import agent

        c.agent = agent.detect()  # set when an agent runs this command: the band shows its colour
    if cmd in ("screenshot", "shot"):
        path = args.output
        if not path:
            settings.runtime_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
            path = str(settings.runtime_dir / f"shot-{time.strftime('%H%M%S')}-{os.getpid()}.png")
        fmt = args.format or ("jpeg" if path.lower().endswith((".jpg", ".jpeg")) else "png")
        params = {"monitor": monitor(args), "region": args.region, "format": fmt, "path": absolute_path(path)}
        if args.native:
            params.update(max_side=0, max_pixels=0)
        elif args.max_side is not None:
            params.update(max_side=args.max_side, max_pixels=0)
        if args.wait is not None:
            params["wait"] = {"settle_ms": args.wait}
        r = request(c, "screenshot", **params)
        r.pop("monitors", None)
        output(r)
    elif cmd == "click":
        request(
            c,
            "actions",
            steps=[
                {
                    "op": "click",
                    **target(args, args.x, args.y),
                    "button": args.button,
                    "count": args.count,
                    "mods": args.mods,
                }
            ],
        )
    elif cmd == "move":
        request(
            c,
            "actions",
            steps=[
                {
                    "op": "move",
                    **target(args, args.x, args.y),
                    "smooth": args.duration > 0,
                    "duration_ms": args.duration,
                }
            ],
        )
    elif cmd == "drag":
        step: dict[str, object] = {
            "op": "drag",
            "path": [[args.x1, args.y1], [args.x2, args.y2]],
            "button": args.button,
            "duration_ms": args.duration,
            "mods": args.mods,
        }
        if args.glob:
            step["global"] = True
        else:
            step["monitor"] = monitor(args)
        request(c, "actions", steps=[step])
    elif cmd == "scroll":
        n = args.amount
        step = {
            "op": "scroll",
            "dx": {"left": -n, "right": n}.get(args.direction, 0),
            "dy": {"up": -n, "down": n}.get(args.direction, 0),
            "mods": args.mods,
        }
        if args.at:
            step.update(target(args, args.at[0], args.at[1]))
        request(c, "actions", steps=[step])
    elif cmd == "type":
        text = args.text if args.text is not None else sys.stdin.read()
        if args.enter:
            text += "\n"
        r = request(
            c,
            "actions",
            steps=[
                {"op": "type", "text": text, "paste": args.paste, "paste_keys": args.paste_keys, "delay_ms": args.delay}
            ],
        )
        if r["results"][0].get("pasted"):
            print(f"note: {r['results'][0]['pasted']} characters were delivered via clipboard paste", file=sys.stderr)
    elif cmd == "key":
        request(c, "actions", steps=[{"op": "key", "keys": " ".join(args.keys), "repeat": args.repeat}])
    elif cmd in ("clipboard", "clip"):
        if args.action == "set":
            text = args.text if args.text is not None else sys.stdin.read()
            request(c, "clipboard_set", text=text)
        else:
            got = request(c, "clipboard_get")
            if "text" in got:
                sys.stdout.write(got["text"])
                if sys.stdout.isatty() and not got["text"].endswith("\n"):
                    sys.stdout.write("\n")
            elif "image" in got:
                path = args.output or str(settings.runtime_dir / ("clipboard." + got["mime"].split("/")[-1]))
                with Path(path).open("wb") as f:
                    f.write(base64.b64decode(got["image"]))
                print(path)
            else:
                return 1
    elif cmd in ("windows", "win"):
        from ..mcp import format_windows

        if args.action == "list":
            r = request(c, "windows", action="list")
            output(r) if args.json else print(format_windows(r["windows"], r.get("state")))
        else:
            params = {k: getattr(args, k) for k in ("id", "match") if getattr(args, k) is not None}
            params.update({k: getattr(args, k) for k in ("x", "y", "width", "height") if getattr(args, k) != -1})
            r = request(c, "windows", action=args.action, **params)
            output(r) if args.json else print(format_windows([r["window"]]).splitlines()[-1])
            if r.get("note") and not args.json:
                print(f"note: {r['note']}", file=sys.stderr)
    elif cmd == "perf":
        if args.history:
            from ..mcp import format_history

            r = request(c, "perf", kind="history", seconds=args.history, points=30)
            output(r) if args.json else print(format_history(r))
        elif args.events:
            output(request(c, "perf", kind="events"))
        else:
            try:
                while True:
                    r = request(c, "perf", kind="snapshot", top=args.top)
                    output(r["snapshot"]) if args.json else print(r["text"], flush=True)
                    if not args.watch:
                        break
                    time.sleep(2)
                    print()
            except KeyboardInterrupt:
                pass
    elif cmd == "record":
        return record(c, args, settings)
    elif cmd == "agents":
        from .. import agents

        color = sys.stdout.isatty() and not os.environ.get("NO_COLOR")
        try:
            while True:
                snap = request(c, "agents")
                text = (
                    json.dumps(snap, indent=2, ensure_ascii=False)
                    if args.json
                    else agents.format_snapshot(snap, color=color)
                )
                print(("\033[H\033[J" if args.watch and color else "") + text, flush=True)
                if not args.watch:
                    break
                time.sleep(1)
        except KeyboardInterrupt:
            pass
    elif cmd == "monitors":
        output(request(c, "monitors"))
    elif cmd == "status":
        output(request(c, "status"))
    elif cmd == "session":
        output(request(c, "session", action=args.action))
    elif cmd == "overlay":
        output(request(c, "overlay", action=args.action, kind=args.kind, seconds=args.seconds, monitor=monitor(args)))
    elif cmd == "stop":
        with contextlib.suppress(DaemonUnavailable):
            request(c, "shutdown")
    return 0


def run_command(cmd: str, args: argparse.Namespace) -> int:
    """Convert daemon failures to command failures."""
    try:
        return run(cmd, args, configuration.load())
    except (DaemonError, DaemonUnavailable) as error:
        raise CliError(str(error)) from error
