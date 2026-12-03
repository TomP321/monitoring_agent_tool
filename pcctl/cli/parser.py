"""Argument parser for the pcctl command."""

import argparse

from .. import __version__
from .help_text import EPILOG, LOG_EPILOG, RECORD_EPILOG


def build_parser() -> argparse.ArgumentParser:
    """Build the command parser without executing a command."""
    p = argparse.ArgumentParser(
        prog="pcctl",
        description="Desktop control, screen feedback and performance telemetry for AI agents (GNOME/Wayland).",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--version", action="version", version=f"pcctl {__version__}")
    sub = p.add_subparsers(dest="cmd", metavar="command")

    def pos(sp: argparse.ArgumentParser) -> None:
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
