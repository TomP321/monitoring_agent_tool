"""Agent hook entry point for journaling, live state and performance notes."""

import json
import os
import socket
import sys
from types import MappingProxyType

from . import activity
from . import agent as agent_mod
from . import configuration_values as config

BAND = MappingProxyType(
    {
        "prompt": "end",
        "stop": "end",
        "session-end": "end",
        "pre-tool": "alive",
        "post-tool": "alive",
        "tool-failed": "alive",
    }
)


def ask(
    method: str, params: dict[str, object], timeout: float = 0.6, *, socket_path: str | None = None
) -> dict[str, str] | None:
    """Send a hook request with the short socket deadline."""
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(socket_path or config.SOCKET)
        s.sendall(json.dumps({"id": 1, "method": method, "params": params}).encode() + b"\n")
        buf = b""
        while not buf.endswith(b"\n"):
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
        return json.loads(buf).get("result")  # type: ignore[no-any-return]
    finally:
        s.close()


def offline(
    cfg: dict[str, object], ops: list[activity.Wire], who: agent_mod.Identity | None, *, state_dir: str, **about: object
) -> None:
    """The daemon cannot be reached: keep the record anyway, writing the journal ourselves."""
    try:
        if who and ops and cfg.get("journal_tools", True):
            from . import journal

            os.makedirs(state_dir, mode=0o700, exist_ok=True)  # noqa: PTH103 - keep pathlib off the hot path
            book = journal.Journal(cfg, path=config.join_path(state_dir, "activity.jsonl"))
            for o in ops:
                book.write(
                    activity.make_entry(
                        o,
                        who,
                        client=about.get("client"),
                        session=about.get("session"),
                        cwd=about.get("cwd"),
                        model=about.get("model"),
                    )
                )
    except Exception:
        pass


def trace(dump: str | None, *what: object) -> None:
    """Append debugging output when the hook dump directory exists."""
    if dump:
        try:
            with open(os.path.join(dump, "trace.log"), "a", encoding="utf-8") as f:  # noqa: PTH123, PTH118
                f.write(" ".join(str(w) for w in what) + "\n")
        except OSError:
            pass


def main(argv: list[str]) -> int:
    """Run one agent hook, always returning success."""
    event = argv[0] if argv else ""
    if event in ("-h", "--help"):
        print("usage: pcctl hook {" + ",".join(activity.EVENTS) + "} < JSON")
        return 0
    paths = config.path_values()
    state_dir, socket_path = paths["STATE_DIR"], paths["SOCKET"]
    dump = os.path.join(state_dir, "hook-dump")  # noqa: PTH118 - keep pathlib off the hot path

    dump_dir = dump if os.path.isdir(dump) else None  # noqa: PTH112
    try:
        data: object = {}
        if not sys.stdin.isatty():
            raw = sys.stdin.read()
            if raw.strip():
                data = json.loads(raw)
                if dump_dir:
                    with open(os.path.join(dump_dir, f"{event}.jsonl"), "a", encoding="utf-8") as f:  # noqa: PTH123, PTH118
                        f.write(raw.strip() + "\n")
        if event not in activity.EVENTS or not isinstance(data, dict):
            return 0
        session = str(data.get("session_id") or os.getppid())
        client = f"hook:{session}"
        who = agent_mod.detect()
        cfg: dict[str, object] = config.load(paths["CONFIG_FILE"])
        ops: list[activity.Wire] = []
        if who and cfg.get("journal", True):
            ops = activity.from_hook(event, data, text=bool(cfg.get("journal_text", True)))
        about: dict[str, object] = {
            "client": client,
            "session": session,
            "cwd": data.get("cwd"),
            "model": data.get("model"),
        }
        params: dict[str, object] = dict(about, event=event, ops=ops, call=data.get("tool_use_id"))
        if who:
            params["agent"] = dict(who, event=BAND[event]) if event in BAND else dict(who)
        trace(dump_dir, event, "ppid", os.getppid(), "who", who, "ops", [o.get("op") for o in ops])
        try:
            res = ask("hook", params, timeout=1.0 if event == "session-start" else 0.6, socket_path=socket_path)
        except OSError as e:
            trace(dump_dir, event, "daemon unreachable:", repr(e))
            if event != "session-start":
                offline(cfg, [] if event == "pre-tool" else ops, who, state_dir=state_dir, **about)
                return 0
            from .client import start_daemon  # first use after boot: bring the daemon up

            start_daemon(wait=4.0)
            try:
                res = ask("hook", params, timeout=1.5, socket_path=socket_path)
            except OSError:
                offline(cfg, ops, who, state_dir=state_dir, **about)
                res = None
        if event == "session-start":
            text = (
                "pcctl is installed on this machine: MCP server `pc` (screenshot, record, click, type, key, "
                "scroll, drag, windows, clipboard, perf) and the `pcctl` shell command give you screen feedback, "
                "mouse/keyboard control and hardware telemetry. Substantial performance changes are reported "
                "to you automatically. `pcctl agents` shows the other agents working on this PC and "
                "`pcctl log` what they did."
            )
            if res and res.get("text"):
                text += "\nCurrent load: " + res["text"]
            sys.stdout.write(text + "\n")
        elif res and res.get("text"):
            if event == "post-tool":
                sys.stdout.write(
                    json.dumps(
                        {"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": res["text"]}}
                    )
                    + "\n"
                )
            elif event == "prompt":
                sys.stdout.write(res["text"] + "\n")
    except Exception as e:
        trace(dump_dir, event, "failed:", repr(e))
    return 0
