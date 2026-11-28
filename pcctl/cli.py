"""Command line interface: the same capabilities as the MCP server, for shells, scripts and other agents."""

import argparse
import base64
import json
import os
import sys
import time

from . import __version__, config
from .client import Client, DaemonError, DaemonUnavailable

EPILOG = """\
examples:
  pcctl screenshot -o /tmp/s.png             capture the primary monitor (downscaled for models)
  pcctl screenshot -m 1 --native -o s.png    second monitor at native resolution
  pcctl click 1200 640                       click at pixel (1200,640) of monitor 0
  pcctl click 3000 500 --global              ...or at desktop coordinates spanning all monitors
  pcctl type 'ciao è €' --enter              type text in the active layout
  pcctl key ctrl+shift+t alt+1               press shortcuts in sequence
  pcctl scroll down 5 --at 800 600
  pcctl drag 100 100 600 400
  pcctl windows                              list windows (needs the GNOME extension, active after re-login)
  pcctl windows focus --match firefox
  pcctl clipboard get | pcctl clipboard set 'text'
  pcctl perf [--watch] [--json]              CPU / RAM / GPU / VRAM / temperatures / top processes
  pcctl status | pcctl doctor                health of daemon, session, registration in Claude Code and Codex
  pcctl ensure                               (re)install everything: daemon, MCP registration, hooks, extension

Coordinates are pixels of the chosen monitor (-m, default 0 = primary) unless --global is given.
MCP clients get the same features as tools named screenshot, click, move, drag, scroll, type, key, actions,
clipboard, windows and perf (server name: pc)."""


def build_parser():
    p = argparse.ArgumentParser(prog="pcctl", description="Desktop control, screen feedback and performance "
                                "telemetry for AI agents (GNOME/Wayland).", epilog=EPILOG,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--version", action="version", version=f"pcctl {__version__}")
    sub = p.add_subparsers(dest="cmd", metavar="command")

    def pos(sp):
        sp.add_argument("-m", "--monitor", default=None, help="monitor index or connector (default 0)")
        sp.add_argument("--global", dest="glob", action="store_true", help="x/y are desktop coordinates")

    s = sub.add_parser("screenshot", aliases=["shot"], help="capture the screen to a file")
    s.add_argument("-o", "--output", help="file to write (default: a new file in the runtime dir)")
    s.add_argument("-m", "--monitor", default=None)
    s.add_argument("-r", "--region", nargs=4, type=float, metavar=("X", "Y", "W", "H"),
                   help="capture only this pixel region of the monitor")
    s.add_argument("--native", action="store_true", help="do not downscale")
    s.add_argument("--max-side", type=int, default=None)
    s.add_argument("-f", "--format", choices=["auto", "png", "jpeg"], default=None)
    s.add_argument("-w", "--wait", type=int, default=None, metavar="MS",
                   help="wait MS, then until the screen is still, before capturing")

    s = sub.add_parser("click", help="click at X Y")
    s.add_argument("x", type=float), s.add_argument("y", type=float)
    s.add_argument("-b", "--button", default="left"), s.add_argument("-c", "--count", type=int, default=1)
    s.add_argument("--mods", default=None, help="modifiers to hold, e.g. ctrl+shift")
    pos(s)

    s = sub.add_parser("move", help="move the pointer to X Y")
    s.add_argument("x", type=float), s.add_argument("y", type=float)
    pos(s)

    s = sub.add_parser("drag", help="drag from X1 Y1 to X2 Y2")
    for n in ("x1", "y1", "x2", "y2"):
        s.add_argument(n, type=float)
    s.add_argument("-b", "--button", default="left"), s.add_argument("--duration", type=int, default=500)
    s.add_argument("--mods", default=None)
    pos(s)

    s = sub.add_parser("scroll", help="scroll the wheel: up|down|left|right [N]")
    s.add_argument("direction", choices=["up", "down", "left", "right"])
    s.add_argument("amount", type=int, nargs="?", default=3)
    s.add_argument("--at", nargs=2, type=float, metavar=("X", "Y"))
    s.add_argument("--mods", default=None)
    pos(s)

    s = sub.add_parser("type", help="type text into the focused application")
    s.add_argument("text", nargs="?", help="text (read from stdin when omitted)")
    s.add_argument("--enter", action="store_true"), s.add_argument("--paste", action="store_true")
    s.add_argument("--paste-keys", default="ctrl+v"), s.add_argument("--delay", type=int, default=None)

    s = sub.add_parser("key", help="press keys/shortcuts, e.g. ctrl+c  alt+tab  super  F5")
    s.add_argument("keys", nargs="+"), s.add_argument("-n", "--repeat", type=int, default=1)

    s = sub.add_parser("clipboard", aliases=["clip"], help="get or set the clipboard")
    s.add_argument("action", choices=["get", "set"])
    s.add_argument("text", nargs="?")
    s.add_argument("-o", "--output", help="write an image clipboard to this file")

    s = sub.add_parser("windows", aliases=["win"], help="list windows or act on one")
    s.add_argument("action", nargs="?", default="list")
    s.add_argument("--id", type=int), s.add_argument("--match")
    for n in ("x", "y", "width", "height"):
        s.add_argument("--" + n, type=int, default=-1)
    s.add_argument("--json", action="store_true")

    s = sub.add_parser("perf", help="CPU, RAM, GPU, VRAM, temperatures, top processes")
    s.add_argument("--json", action="store_true"), s.add_argument("--watch", action="store_true")
    s.add_argument("--history", type=int, metavar="SECONDS"), s.add_argument("--events", action="store_true")
    s.add_argument("--top", type=int, default=5)

    sub.add_parser("monitors", help="list monitors")
    sub.add_parser("status", help="daemon and session status (JSON)")
    s = sub.add_parser("session", help="open/close the desktop session, or release stuck keys")
    s.add_argument("action", choices=["open", "close", "release", "status"])
    s = sub.add_parser("doctor", help="check the whole installation and print what is wrong")
    s = sub.add_parser("ensure", help="install/repair: daemon, MCP registration, hooks, extension")
    s.add_argument("-q", "--quiet", action="store_true"), s.add_argument("--check", action="store_true",
                                                                         help="report only, change nothing")
    s = sub.add_parser("selftest", help="end-to-end test with a temporary full-screen window")
    s.add_argument("-m", "--monitor", type=int, default=None)
    sub.add_parser("mcp", help="run the MCP server on stdio (used by Claude Code / Codex)")
    sub.add_parser("daemon", help="run the daemon in the foreground")
    sub.add_parser("stop", help="stop the daemon")
    sub.add_parser("hook", help="agent hook entry point (session-start | prompt | post-tool)")
    return p


def _mon(args):
    m = getattr(args, "monitor", None)
    return int(m) if isinstance(m, str) and m.lstrip("-").isdigit() else m


def _target(args, x, y):
    d = {"x": x, "y": y}
    if getattr(args, "glob", False):
        d["global"] = True
    else:
        d["monitor"] = _mon(args)
    return d


def main(argv):
    parser = build_parser()
    args = parser.parse_args(argv)
    cmd = args.cmd
    if cmd is None:
        parser.print_help()
        return 0
    if cmd == "daemon":
        from .daemon import main as daemon_main
        return daemon_main()
    if cmd == "mcp":
        from .mcp import main as mcp_main
        return mcp_main()
    if cmd == "ensure":
        from .ensure import main as ensure_main
        return ensure_main(quiet=args.quiet, check=args.check)
    if cmd == "doctor":
        from .ensure import doctor
        return doctor()
    if cmd == "selftest":
        from .selftest import main as selftest_main
        return selftest_main(args.monitor)
    try:
        return run(cmd, args)
    except (DaemonError, DaemonUnavailable) as e:
        print(f"pcctl: {e}", file=sys.stderr)
        return 1
    except BrokenPipeError:
        return 0


def run(cmd, args):
    c = Client("cli", autostart=cmd != "stop")
    out = lambda o: print(json.dumps(o, indent=2, ensure_ascii=False))  # noqa: E731
    if cmd in ("screenshot", "shot"):
        path = args.output
        if not path:
            os.makedirs(config.RUNTIME_DIR, mode=0o700, exist_ok=True)
            path = os.path.join(config.RUNTIME_DIR, f"shot-{time.strftime('%H%M%S')}-{os.getpid()}.png")
        fmt = args.format or ("jpeg" if path.lower().endswith((".jpg", ".jpeg")) else "png")
        params = {"monitor": _mon(args), "region": args.region, "format": fmt, "path": os.path.abspath(path)}
        if args.native:
            params.update(max_side=0, max_pixels=0)
        elif args.max_side is not None:
            params.update(max_side=args.max_side, max_pixels=0)
        if args.wait is not None:
            params["wait"] = {"settle_ms": args.wait}
        r = c.call("screenshot", **params)
        r.pop("monitors", None)
        out(r)
    elif cmd == "click":
        c.call("actions", steps=[{"op": "click", **_target(args, args.x, args.y), "button": args.button,
                                  "count": args.count, "mods": args.mods}])
    elif cmd == "move":
        c.call("actions", steps=[{"op": "move", **_target(args, args.x, args.y)}])
    elif cmd == "drag":
        step = {"op": "drag", "path": [[args.x1, args.y1], [args.x2, args.y2]], "button": args.button,
                "duration_ms": args.duration, "mods": args.mods}
        if args.glob:
            step["global"] = True
        else:
            step["monitor"] = _mon(args)
        c.call("actions", steps=[step])
    elif cmd == "scroll":
        n = args.amount
        step = {"op": "scroll", "dx": {"left": -n, "right": n}.get(args.direction, 0),
                "dy": {"up": -n, "down": n}.get(args.direction, 0), "mods": args.mods}
        if args.at:
            step.update(_target(args, args.at[0], args.at[1]))
        c.call("actions", steps=[step])
    elif cmd == "type":
        text = args.text if args.text is not None else sys.stdin.read()
        if args.enter:
            text += "\n"
        r = c.call("actions", steps=[{"op": "type", "text": text, "paste": args.paste,
                                      "paste_keys": args.paste_keys, "delay_ms": args.delay}])
        if r["results"][0].get("pasted"):
            print(f"note: {r['results'][0]['pasted']} characters were delivered via clipboard paste", file=sys.stderr)
    elif cmd == "key":
        c.call("actions", steps=[{"op": "key", "keys": " ".join(args.keys), "repeat": args.repeat}])
    elif cmd in ("clipboard", "clip"):
        if args.action == "set":
            text = args.text if args.text is not None else sys.stdin.read()
            c.call("clipboard_set", text=text)
        else:
            got = c.call("clipboard_get")
            if "text" in got:
                sys.stdout.write(got["text"])
                if sys.stdout.isatty() and not got["text"].endswith("\n"):
                    sys.stdout.write("\n")
            elif "image" in got:
                path = args.output or os.path.join(config.RUNTIME_DIR, "clipboard." + got["mime"].split("/")[-1])
                with open(path, "wb") as f:
                    f.write(base64.b64decode(got["image"]))
                print(path)
            else:
                return 1
    elif cmd in ("windows", "win"):
        from .mcp import format_windows
        if args.action == "list":
            r = c.call("windows", action="list")
            out(r) if args.json else print(format_windows(r["windows"], r.get("state")))
        else:
            params = {k: getattr(args, k) for k in ("id", "match") if getattr(args, k) is not None}
            params.update({k: getattr(args, k) for k in ("x", "y", "width", "height") if getattr(args, k) != -1})
            r = c.call("windows", action=args.action, **params)
            out(r) if args.json else print(format_windows([r["window"]]).splitlines()[-1])
            if r.get("note") and not args.json:
                print(f"note: {r['note']}", file=sys.stderr)
    elif cmd == "perf":
        if args.history:
            from .mcp import format_history
            r = c.call("perf", kind="history", seconds=args.history, points=30)
            out(r) if args.json else print(format_history(r))
        elif args.events:
            out(c.call("perf", kind="events"))
        else:
            while True:
                r = c.call("perf", kind="snapshot", top=args.top)
                out(r["snapshot"]) if args.json else print(r["text"])
                if not args.watch:
                    break
                time.sleep(2)
                print()
    elif cmd == "monitors":
        out(c.call("monitors"))
    elif cmd == "status":
        out(c.call("status"))
    elif cmd == "session":
        out(c.call("session", action=args.action))
    elif cmd == "stop":
        try:
            c.call("shutdown")
        except DaemonUnavailable:
            pass
    return 0
