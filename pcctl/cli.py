"""Command line interface: the same capabilities as the MCP server, for shells, scripts and other agents."""

import argparse
import base64
import json
import os
import sys
import time

from . import __version__
from . import configuration as config
from .client import Client, DaemonError, DaemonUnavailable

EPILOG = """\
examples:
  pcctl screenshot -o /tmp/s.png             capture the agents' monitor (downscaled for models)
  pcctl move 900 500 -d 1500                 glide the pointer there in a second and a half
  pcctl screenshot -m 1 --native -o s.png    second monitor at native resolution
  pcctl click 1200 640 -m 0                  click at pixel (1200,640) of monitor 0
  pcctl click 3000 500 --global              ...or at desktop coordinates spanning all monitors
  pcctl type 'ciao è €' --enter              type text in the active layout
  pcctl key ctrl+shift+t alt+1               press shortcuts in sequence
  pcctl scroll down 5 --at 800 600
  pcctl drag 100 100 600 400
  pcctl windows                              list windows (needs the GNOME extension, active after re-login)
  pcctl windows focus --match firefox
  pcctl clipboard get | pcctl clipboard set 'text'
  pcctl perf [--watch] [--json]              CPU / RAM / GPU / VRAM / temperatures / top processes
  pcctl overlay show codex -s 8              preview the "agent at work" band (orange Claude, grey Codex,
                                             blue any other agent)
  pcctl record start -t 20 [--mp4] | stop    record a monitor to a WebM or MP4 video (see `pcctl record -h`)
  pcctl agents [-w]                          the agents running now: working / waiting for you / idle, and on what
  pcctl panel                                the same, live, in a window: agents, activity stream, hardware load
  pcctl log [-f] [--since 2h] [--summary]    what agents did on this PC: commands, file changes, desktop use
  pcctl status | pcctl doctor                health of daemon, session, registration in Claude Code and Codex
  pcctl ensure                               (re)install everything: daemon, MCP registration, hooks, extension

Coordinates are pixels of the chosen monitor (-m; default: the monitor set aside for agents, "default_monitor"
in the configuration, normally the second one) unless --global is given.
MCP clients get the same features as tools named screenshot, record, click, move, drag, scroll, type, key,
actions, clipboard, windows and perf (server name: pc)."""


RECORD_EPILOG = """\
examples:
  pcctl record start                    record the agents' monitor until `pcctl record stop` (or the time limit)
  pcctl record start -m 1 -t 30 --wait  record monitor 1 for 30 seconds and return when the file is ready
  pcctl record start -o demo.webm --max-side 1280 --fps 15      smaller, lighter video
  pcctl record start -o demo.mp4        MP4 (H.264) instead of WebM: plays everywhere, easy to share
  pcctl record start --mp4 -t 20        the same, in the default folder
  pcctl record stop                     end it: prints the file, its duration and size
  pcctl record status                   what is being recorded, what was recorded lately, where files go
  pcctl record list                     the recordings on disk: when, by which agent session, how long
  pcctl record frames demo.webm -n 8    8 stills spread over a recording, as JPEG files

Files are WebM (VP8) or MP4 (H.264, encoded by the graphics card when it can), by default in <Videos>/pcctl;
"record_format": "mp4" in ~/.config/pcctl/config.json makes MP4 the default. Only what changes on screen is
encoded, so a still screen costs almost nothing. A recording nobody stops ends by itself after "record_max_s"
(default 1800 s)."""

LOG_EPILOG = """\
examples:
  pcctl log                          the latest 40 operations
  pcctl log -f                       watch live what agents are doing
  pcctl log -a --since today         everything that changed something today (no screenshots, reads, prompts)
  pcctl log -k shell,file --since 2h commands run and files changed in the last two hours
  pcctl log --summary --since 7d     sessions of the last week: who, when, how much, in which applications
  pcctl log --agent codex -e         operations by Codex that failed
  pcctl log -g firefox --since 2h    whatever touched Firefox in the last two hours
  pcctl log --json --since 1h | jq 'select(.op == "type") | .d.text'

Each line: time, who (agent:pid of the agent process, or "manual" for a command no agent ran), what, the
focused window, and the error if it failed. Desktop use is recorded by the daemon, everything else (shell
commands, file changes, reads, searches, prompts, end of turns) is reported by the agents' hooks.
Settings in ~/.config/pcctl/config.json: "journal_text": false keeps only the length of typed text, commands
and prompts; "journal_tools": false records desktop use only; "journal": false switches the journal off."""


def build_parser():
    p = argparse.ArgumentParser(
        prog="pcctl",
        description="Desktop control, screen feedback and performance telemetry for AI agents (GNOME/Wayland).",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--version", action="version", version=f"pcctl {__version__}")
    sub = p.add_subparsers(dest="cmd", metavar="command")

    def pos(sp):
        sp.add_argument("-m", "--monitor", default=None, help="monitor index or connector (default: the agents' one)")
        sp.add_argument("--global", dest="glob", action="store_true", help="x/y are desktop coordinates")

    s = sub.add_parser("screenshot", aliases=["shot"], help="capture the screen to a file")
    s.add_argument("-o", "--output", help="file to write (default: a new file in the runtime dir)")
    s.add_argument("-m", "--monitor", default=None)
    s.add_argument(
        "-r",
        "--region",
        nargs=4,
        type=float,
        metavar=("X", "Y", "W", "H"),
        help="capture only this pixel region of the monitor",
    )
    s.add_argument("--native", action="store_true", help="do not downscale")
    s.add_argument("--max-side", type=int, default=None)
    s.add_argument("-f", "--format", choices=["auto", "png", "jpeg"], default=None)
    s.add_argument(
        "-w",
        "--wait",
        type=int,
        default=None,
        metavar="MS",
        help="wait MS, then until the screen is still, before capturing",
    )

    s = sub.add_parser("click", help="click at X Y")
    s.add_argument("x", type=float), s.add_argument("y", type=float)
    s.add_argument("-b", "--button", default="left"), s.add_argument("-c", "--count", type=int, default=1)
    s.add_argument("--mods", default=None, help="modifiers to hold, e.g. ctrl+shift")
    pos(s)

    s = sub.add_parser("move", help="move the pointer to X Y")
    s.add_argument("x", type=float), s.add_argument("y", type=float)
    s.add_argument(
        "-d",
        "--duration",
        type=int,
        default=0,
        metavar="MS",
        help="glide there in MS milliseconds instead of jumping, so that it can be followed",
    )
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

    s = sub.add_parser(
        "record",
        help="record a monitor to a video file: start | stop | status | list | frames",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=RECORD_EPILOG,
    )
    s.add_argument("action", choices=["start", "stop", "status", "list", "frames"])
    s.add_argument(
        "target",
        nargs="?",
        help="stop: recording id (default: the one running); frames: video file or recording id (default: the latest)",
    )
    s.add_argument("-m", "--monitor", default=None, help="monitor index or connector (default: the agents' one)")
    s.add_argument("-t", "--seconds", type=float, default=None, help="stop by itself after this many seconds")
    s.add_argument("--fps", type=int, default=None, help="frames per second at most (default 30)")
    s.add_argument(
        "--max-side",
        type=int,
        default=None,
        help="longest side in pixels: of the video for start (default native), of the stills for frames",
    )
    s.add_argument("-o", "--output", help="start: video file to write (.webm or .mp4); frames: folder for the stills")
    s.add_argument(
        "--mp4",
        dest="format",
        action="store_const",
        const="mp4",
        default=None,
        help="start: record MP4 (H.264) instead of the default format",
    )
    s.add_argument("--webm", dest="format", action="store_const", const="webm", help="start: record WebM (VP8)")
    s.add_argument("-n", "--frames", type=int, default=None, help="frames: how many stills (default 6)")
    s.add_argument(
        "--wait", action="store_true", help="start: return only when the recording has ended (Ctrl+C stops it)"
    )

    sub.add_parser("monitors", help="list monitors")
    sub.add_parser("status", help="daemon and session status (JSON)")
    s = sub.add_parser("session", help="open/close the desktop session, or release stuck keys")
    s.add_argument("action", choices=["open", "close", "release", "status"])
    s = sub.add_parser("doctor", help="check the whole installation and print what is wrong")
    s = sub.add_parser("ensure", help="install/repair: daemon, MCP registration, hooks, extension")
    u = sub.add_parser(
        "uninstall",
        help="remove what ensure installed: daemon, MCP registration, hooks, notes, extension link, command (sources, settings and journal stay)",
    )
    u.add_argument("--check", action="store_true", help="only say what would be removed")
    (
        s.add_argument("-q", "--quiet", action="store_true"),
        s.add_argument("--check", action="store_true", help="report only, change nothing"),
    )
    s = sub.add_parser("selftest", help="end-to-end test with a temporary full-screen window")
    s.add_argument("-m", "--monitor", type=int, default=None)
    s = sub.add_parser(
        "mcp",
        help="run the MCP server on stdio (used by Claude Code / Codex), or over HTTP "
        "with --http for clients on other machines",
        description="Without options: the MCP server on stdio. With --http: the same server over "
        "HTTP (POST /mcp), plus the tools a remote client needs (shell, files, log, "
        "agents) and file transfer at /files/<path>. API keys: PCCTL_GATEWAY_KEYS "
        "(a file, one key per line, optionally name:key) or PCCTL_GATEWAY_KEY; "
        "without keys only loopback clients are served. Put a TLS reverse proxy in "
        "front of it (see sandbox/).",
    )
    s.add_argument("--http", metavar="HOST:PORT", help="serve MCP over HTTP on this address, e.g. 127.0.0.1:8765")
    s.add_argument(
        "--no-auth",
        action="store_true",
        help="with --http: do not ask for an API key (only behind a proxy that authenticates)",
    )
    sub.add_parser("daemon", help="run the daemon in the foreground")
    sub.add_parser("stop", help="stop the daemon")
    s = sub.add_parser("overlay", help="preview the band shown while an agent uses the PC: show|hide|status")
    s.add_argument("action", nargs="?", choices=["show", "hide", "status"], default="status")
    s.add_argument("kind", nargs="?", choices=["claude", "codex", "other"], default="claude")
    s.add_argument("-s", "--seconds", type=float, default=5.0, help="how long to show it (default 5)")
    s.add_argument("-m", "--monitor", default=None, help="only on this monitor (default: every monitor)")
    sub.add_parser(
        "hook",
        help="agent hook entry point (session-start | prompt | pre-tool | post-tool | "
        "tool-failed | notify | stop | session-end)",
    )
    s = sub.add_parser("agents", help="the agents running on this PC and what each one is doing right now")
    (
        s.add_argument("--json", action="store_true"),
        s.add_argument("-w", "--watch", action="store_true", help="refresh every second (Ctrl+C to stop)"),
    )
    s = sub.add_parser(
        "task-view", help="follow a task of the HTTP gateway live: TASK_DIR N (what the agent does in message N)"
    )
    s.add_argument("rest", nargs=argparse.REMAINDER)
    s = sub.add_parser(
        "task-run",
        help="run message N of a gateway task here, in the foreground: TASK_DIR N "
        "(inside the task's own container of a sandbox)",
    )
    s.add_argument("dir"), s.add_argument("n", type=int)
    s = sub.add_parser("panel", help="open the window that follows the agents live")
    s.add_argument("--demo", action="store_true", help="show made-up agents and activity instead of the real ones")
    s = sub.add_parser(
        "log",
        help="activity journal: what agents did on this PC (commands, files, desktop)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=LOG_EPILOG,
        description="Show the activity journal: every shell command, file change, read and search "
        "an agent made, the prompts it received, and every screenshot, click, key "
        "press, typed text, clipboard access and window action that went through "
        "pcctl, with the agent behind it and the window it landed in.",
    )
    s.add_argument(
        "-n",
        "--lines",
        type=int,
        default=None,
        metavar="N",
        help="show the newest N operations (default 40; everything when a period is given; 0 = all)",
    )
    s.add_argument("-f", "--follow", action="store_true", help="keep running and print operations as they happen")
    s.add_argument(
        "--since",
        metavar="WHEN",
        help="from this moment: 30m, 2h, 3d, today, yesterday, 16:30, 2026-11-28, '2026-11-28 16:30'",
    )
    s.add_argument("--until", metavar="WHEN", help="up to this moment (same formats)")
    s.add_argument("--agent", metavar="WHO", help="claude, codex, other, manual, or one session such as claude:4821")
    s.add_argument(
        "--op",
        metavar="OPS",
        help="only these operations, comma separated: shell, edit, read, search, "
        "web, subagent, tool, prompt, turn_end, waiting, screenshot, click, "
        "move, drag, scroll, key, type, clipboard_get, clipboard_set, "
        "windows, window, record, session",
    )
    s.add_argument(
        "-k",
        "--kind",
        metavar="KINDS",
        help="only these kinds, comma separated: desktop (input, clipboard, windows), shell (commands), "
        "file (changes), look (screenshots, reads, searches, web), agent (prompts, turns), other",
    )
    s.add_argument(
        "-a",
        "--acts",
        action="store_true",
        help="only operations that change something (hide screenshots, lists, reads, searches, prompts)",
    )
    s.add_argument("-e", "--errors", action="store_true", help="only operations that failed")
    s.add_argument("-g", "--grep", metavar="TEXT", help="only lines containing TEXT (case-insensitive)")
    s.add_argument(
        "--summary", action="store_true", help="one block per agent session instead of one line per operation"
    )
    s.add_argument("--json", action="store_true", help="raw journal lines (JSON), e.g. for jq")
    s.add_argument("--path", action="store_true", help="print where the journal file is and exit")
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
        if args.http:
            from .gateway import main as gateway_main

            return gateway_main(args.http, no_auth=args.no_auth)
        from .mcp import main as mcp_main

        return mcp_main()
    if cmd == "ensure":
        from .ensure import main as ensure_main

        return ensure_main(quiet=args.quiet, check=args.check)
    if cmd == "doctor":
        from .ensure import doctor

        return doctor()
    if cmd == "uninstall":
        from .ensure import uninstall_main

        return uninstall_main(check=args.check)
    if cmd == "log":
        from . import journal

        try:
            return journal.main(args)
        except BrokenPipeError:
            return 0
    if cmd == "task-view":
        from .taskview import main as taskview_main

        return taskview_main(args.rest)
    if cmd == "task-run":
        from .tasks import run_turn

        return run_turn(os.path.abspath(args.dir), args.n)
    if cmd == "panel":
        from .panel import main as panel_main

        return panel_main(["--demo"] if args.demo else [])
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


def record(c, args, out):
    if args.action == "start":
        info = c.call(
            "record",
            action="start",
            monitor=_mon(args),
            fps=args.fps,
            seconds=args.seconds,
            max_side=args.max_side,
            path=os.path.abspath(args.output) if args.output else None,
            format=args.format,
        )
        if not args.wait:
            out(info)
            return 0
        print(f"recording {info['id']} -> {info['path']} (Ctrl+C to stop)", file=sys.stderr)
        try:
            while any(r["id"] == info["id"] for r in c.call("record", action="status")["active"]):
                time.sleep(0.25)
        except KeyboardInterrupt:
            pass
        out(c.call("record", action="stop", id=info["id"]))
    elif args.action == "stop":
        out(c.call("record", action="stop", id=args.target))
    elif args.action == "status":
        out(c.call("record", action="status"))
    elif args.action == "list":
        from . import journal, videos

        status = c.call("record", action="status")
        found = videos.library(
            status["directory"],
            videos.notes(journal.collect(keep=videos.is_record)),
            [r["path"] for r in status["active"]],
        )
        print(videos.format_library(found, color=sys.stdout.isatty() and not os.environ.get("NO_COLOR")))
    else:
        target = args.target
        is_file = bool(target) and os.path.exists(target)
        r = c.call(
            "record",
            action="frames",
            frames=args.frames or 6,
            max_side=args.max_side,
            path=os.path.abspath(target) if is_file else None,
            id=None if is_file else target,
        )
        folder = args.output or os.path.join(config.RUNTIME_DIR, f"frames-{time.strftime('%H%M%S')}-{os.getpid()}")
        os.makedirs(folder, mode=0o700, exist_ok=True)
        for i, f in enumerate(r["frames"], 1):
            name = os.path.join(folder, f"frame-{i:02d}-{f['t']:07.2f}s.jpg")
            with open(name, "wb") as fh:
                fh.write(base64.b64decode(f["data"]))
            print(name)
    return 0


def run(cmd, args):
    c = Client("cli", autostart=cmd != "stop")
    if cmd not in ("overlay", "status", "stop", "agents"):
        from . import agent

        c.agent = agent.detect()  # set when an agent runs this command: the band shows its colour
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
        c.call(
            "actions",
            steps=[
                {
                    "op": "click",
                    **_target(args, args.x, args.y),
                    "button": args.button,
                    "count": args.count,
                    "mods": args.mods,
                }
            ],
        )
    elif cmd == "move":
        c.call(
            "actions",
            steps=[
                {
                    "op": "move",
                    **_target(args, args.x, args.y),
                    "smooth": args.duration > 0,
                    "duration_ms": args.duration,
                }
            ],
        )
    elif cmd == "drag":
        step = {
            "op": "drag",
            "path": [[args.x1, args.y1], [args.x2, args.y2]],
            "button": args.button,
            "duration_ms": args.duration,
            "mods": args.mods,
        }
        if args.glob:
            step["global"] = True
        else:
            step["monitor"] = _mon(args)
        c.call("actions", steps=[step])
    elif cmd == "scroll":
        n = args.amount
        step = {
            "op": "scroll",
            "dx": {"left": -n, "right": n}.get(args.direction, 0),
            "dy": {"up": -n, "down": n}.get(args.direction, 0),
            "mods": args.mods,
        }
        if args.at:
            step.update(_target(args, args.at[0], args.at[1]))
        c.call("actions", steps=[step])
    elif cmd == "type":
        text = args.text if args.text is not None else sys.stdin.read()
        if args.enter:
            text += "\n"
        r = c.call(
            "actions",
            steps=[
                {"op": "type", "text": text, "paste": args.paste, "paste_keys": args.paste_keys, "delay_ms": args.delay}
            ],
        )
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
    elif cmd == "record":
        return record(c, args, out)
    elif cmd == "agents":
        from . import agents

        color = sys.stdout.isatty() and not os.environ.get("NO_COLOR")
        try:
            while True:
                snap = c.call("agents")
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
        out(c.call("monitors"))
    elif cmd == "status":
        out(c.call("status"))
    elif cmd == "session":
        out(c.call("session", action=args.action))
    elif cmd == "overlay":
        out(c.call("overlay", action=args.action, kind=args.kind, seconds=args.seconds, monitor=_mon(args)))
    elif cmd == "stop":
        try:
            c.call("shutdown")
        except DaemonUnavailable:
            pass
    return 0
