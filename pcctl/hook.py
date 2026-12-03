"""Agent hooks (Claude Code and Codex share the same hook contract).

  pcctl hook session-start      -> one-line reminder that the tool exists + current hardware load
  pcctl hook prompt             -> performance changes since this session last heard about them (if any)
  pcctl hook pre-tool           -> nothing to say; the daemon learns which tool call is starting
  pcctl hook post-tool          -> performance changes, as PostToolUse JSON (additionalContext)
  pcctl hook tool-failed        -> nothing to say (PostToolUseFailure: a tool call that ended in an error)
  pcctl hook notify             -> nothing to say (Notification: the agent is waiting for the user)
  pcctl hook stop               -> nothing to say; tells the daemon this agent's turn is over
  pcctl hook session-end        -> nothing to say

Every event also tells the daemon what the agent is doing outside pcctl (the command it ran, the file it
changed, the prompt it got: see activity.py), which goes to the activity journal and to the live state shown
by `pcctl agents` and the panel. And it drives the "agent at work" band (see overlay.py): a tool call keeps
it alive while the agent is busy, the end of a turn or a new prompt takes it down.

A hook must never slow down or break the agent: short socket timeout, no daemon autostart on the hot path,
always exit 0, print nothing when there is nothing to say.
"""

import json
import os
import socket
import sys

from . import activity, agent as agent_mod, config

BAND = {
    "prompt": "end",
    "stop": "end",
    "session-end": "end",
    "pre-tool": "alive",
    "post-tool": "alive",
    "tool-failed": "alive",
}


def _ask(method, params, timeout=0.6):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(config.SOCKET)
        s.sendall(json.dumps({"id": 1, "method": method, "params": params}).encode() + b"\n")
        buf = b""
        while not buf.endswith(b"\n"):
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
        return json.loads(buf).get("result")
    finally:
        s.close()


def _offline(cfg, ops, who, **about):
    """The daemon cannot be reached: keep the record anyway, writing the journal ourselves."""
    try:
        if who and ops and cfg.get("journal_tools", True):
            from . import journal

            os.makedirs(config.STATE_DIR, mode=0o700, exist_ok=True)
            book = journal.Journal(cfg)
            for o in ops:
                book.write(activity.make_entry(o, who, **about))
    except Exception:
        pass


def _trace(dump, *what):
    if dump:
        try:
            with open(os.path.join(dump, "trace.log"), "a", encoding="utf-8") as f:
                f.write(" ".join(str(w) for w in what) + "\n")
        except OSError:
            pass


def main(argv):
    event = argv[0] if argv else ""
    dump = os.path.join(config.STATE_DIR, "hook-dump")  # debugging aid: create the folder to switch it on
    dump = dump if os.path.isdir(dump) else None
    try:
        data = {}
        if not sys.stdin.isatty():
            raw = sys.stdin.read()
            if raw.strip():
                data = json.loads(raw)
                if dump:
                    with open(os.path.join(dump, f"{event}.jsonl"), "a", encoding="utf-8") as f:
                        f.write(raw.strip() + "\n")
        if event not in activity.EVENTS or not isinstance(data, dict):
            return 0
        session = str(data.get("session_id") or os.getppid())
        client = f"hook:{session}"
        who = agent_mod.detect()
        cfg = config.load()
        ops = []
        if who and cfg.get("journal", True):
            ops = activity.from_hook(event, data, text=bool(cfg.get("journal_text", True)))
        about = {"client": client, "session": session, "cwd": data.get("cwd"), "model": data.get("model")}
        params = dict(about, event=event, ops=ops, call=data.get("tool_use_id"))
        if who:
            params["agent"] = dict(who, event=BAND[event]) if event in BAND else dict(who)
        _trace(dump, event, "ppid", os.getppid(), "who", who, "ops", [o.get("op") for o in ops])
        try:
            res = _ask("hook", params, timeout=1.0 if event == "session-start" else 0.6)
        except OSError as e:
            _trace(dump, event, "daemon unreachable:", repr(e))
            if event != "session-start":
                _offline(cfg, [] if event == "pre-tool" else ops, who, **about)
                return 0
            from .client import start_daemon  # first use after boot: bring the daemon up

            start_daemon(wait=4.0)
            try:
                res = _ask("hook", params, timeout=1.5)
            except OSError:
                _offline(cfg, ops, who, **about)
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
        _trace(dump, event, "failed:", repr(e))
    return 0
