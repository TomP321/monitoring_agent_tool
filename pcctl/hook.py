"""Agent hooks (Claude Code and Codex share the same hook contract).

  pcctl hook session-start      -> one-line reminder that the tool exists + current hardware load
  pcctl hook prompt             -> performance changes since this session last heard about them (if any)
  pcctl hook post-tool          -> same, as PostToolUse JSON (additionalContext)
  pcctl hook stop               -> nothing to say; tells the daemon this agent's turn is over

The prompt, post-tool and stop events also drive the "agent at work" band (see overlay.py): a tool call keeps
it alive while the agent is busy, the end of a turn or a new prompt takes it down.

A hook must never slow down or break the agent: short socket timeout, no daemon autostart on the hot path,
always exit 0, print nothing when there is nothing to say.
"""

import json
import os
import socket
import sys

from . import agent as agent_mod, config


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


def main(argv):
    event = argv[0] if argv else ""
    try:
        data = {}
        if not sys.stdin.isatty():
            raw = sys.stdin.read()
            if raw.strip():
                data = json.loads(raw)
        session = str(data.get("session_id") or os.getppid())
        client = f"hook:{session}"
        who = agent_mod.detect()

        def mark(params, event):
            if who:
                params["agent"] = dict(who, event=event)
            return params

        if event == "stop":
            if who:
                _ask("ping", mark({}, "end"))
            return 0
        if event == "session-start":
            try:
                res = _ask("perf", {"kind": "changes", "client": client, "force": True}, timeout=1.0)
            except OSError:
                from .client import start_daemon       # first use after boot: bring the daemon up
                start_daemon(wait=4.0)
                res = _ask("perf", {"kind": "changes", "client": client, "force": True}, timeout=1.5)
            text = ("pcctl is installed on this machine: MCP server `pc` (screenshot, record, click, type, key, "
                    "scroll, drag, windows, clipboard, perf) and the `pcctl` shell command give you screen feedback, "
                    "mouse/keyboard control and hardware telemetry. Substantial performance changes are reported "
                    "to you automatically.")
            if res and res.get("text"):
                text += "\nCurrent load: " + res["text"]
            sys.stdout.write(text + "\n")
        elif event in ("prompt", "post-tool"):
            res = _ask("perf", mark({"kind": "changes", "client": client},
                                    "end" if event == "prompt" else "alive"))
            if res and res.get("text"):
                if event == "post-tool":
                    sys.stdout.write(json.dumps({"hookSpecificOutput": {
                        "hookEventName": "PostToolUse", "additionalContext": res["text"]}}) + "\n")
                else:
                    sys.stdout.write(res["text"] + "\n")
    except Exception:
        pass
    return 0
