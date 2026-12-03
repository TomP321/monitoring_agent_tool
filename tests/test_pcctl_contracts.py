"""Deterministic legacy pcctl contracts without a desktop or live socket."""

import contextlib
import io
import json
import os
import tempfile
import time
import unittest
from argparse import Namespace
from pathlib import Path
from unittest.mock import patch

from pcctl import activity, agents, client, hook, journal, mcp, sessionlog
from pcctl import configuration as config

GOLDEN = Path(__file__).with_name("golden") / "pcctl_core.json"
WHO = {"kind": "codex", "key": "codex:42"}
NOW = 1795889555.0


class Transport:
    def __init__(self, lines):
        self.reader = io.BytesIO(lines)
        self.requests = []

    def makefile(self, mode):
        return self.reader

    def sendall(self, request):
        self.requests.append(request.decode())

    def close(self):
        pass


def capture_client():
    transport = Transport(b'{"id":1,"result":{"text":"first"}}\n{"id":2,"error":"fixture failure"}\n')
    with patch.object(client, "connect", return_value=transport):
        connection = client.Client("fixture", autostart=False)
        connection.agent = {"kind": "codex", "key": "codex:42"}
        result = connection.call("perf", kind="changes")
        try:
            connection.call("status")
        except client.DaemonError as exc:
            error = str(exc)
        connection.close()
    return {"requests": transport.requests, "result": result, "error": error}


def capture():
    results = {"client": capture_client()}
    try:
        with patch.dict(os.environ, {"TZ": "UTC", "NO_COLOR": "1", "PCCTL_FEEDBACK_SCREENSHOT": "1"}):
            time.tzset()
            with tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                cases = [
                    ("session-start", {"model": "fixture", "source": "startup"}),
                    ("prompt", {"prompt": "Check the test"}),
                    ("pre-tool", {"tool_name": "Bash", "tool_input": {"command": "printf hello"}}),
                    ("post-tool", {"tool_name": "Bash", "tool_input": {"command": "printf hello"}, "duration_ms": 500}),
                    ("tool-failed", {"tool_name": "Bash", "tool_input": {"command": "false"}, "error": "Exit code 1"}),
                    ("notify", {"notification_type": "permission_prompt", "message": "Proceed?"}),
                    ("stop", {"last_assistant_message": "Done."}),
                    ("session-end", {"reason": "exit"}),
                ]
                results["hooks"] = []
                entries = []
                for index, (event, payload) in enumerate(cases):
                    payload = dict(payload, cwd="/work/project", session_id="fixture-session")
                    output = io.StringIO()
                    with (
                        patch.object(
                            hook.config,
                            "path_values",
                            return_value={
                                "STATE_DIR": folder,
                                "SOCKET": folder + "/daemon.sock",
                                "CONFIG_FILE": folder + "/config.json",
                            },
                        ),
                        patch.object(hook.config, "load", return_value={}),
                        patch("pcctl.hook.agent_mod.detect", return_value=WHO),
                        patch("pcctl.hook.os.getppid", return_value=42),
                        patch("pcctl.hook.ask", return_value={"text": "fixture load"}) as ask,
                        patch("sys.stdin", io.StringIO(json.dumps(payload))),
                        contextlib.redirect_stdout(output),
                    ):
                        status = hook.main([event])
                    results["hooks"].append(
                        {
                            "event": event,
                            "payload": payload,
                            "request": ask.call_args.args,
                            "options": {k: v for k, v in ask.call_args.kwargs.items() if k != "socket_path"},
                            "stdout": output.getvalue(),
                            "status": status,
                        }
                    )
                    if event != "pre-tool":
                        entries.extend(
                            activity.make_entry(
                                op,
                                WHO,
                                client="hook:fixture-session",
                                session="fixture-session",
                                cwd="/work/project",
                                now=NOW + index,
                            )
                            for op in activity.from_hook(event, payload)
                        )
                path = root / "activity.jsonl"
                book = journal.Journal({}, path=str(path))
                for entry in entries:
                    book.write(entry)
                results["journal_bytes"] = path.read_text()
                results["log"] = {}
                defaults = dict(
                    path=False,
                    since=None,
                    until=None,
                    agent=None,
                    op=None,
                    acts=False,
                    errors=False,
                    grep=None,
                    kind=None,
                    lines=None,
                    summary=False,
                    json=False,
                    follow=False,
                )
                for name, overrides in {
                    "default": {},
                    "summary": {"summary": True},
                    "json": {"json": True},
                    "agent": {"agent": "codex:42"},
                    "op": {"op": "shell"},
                    "acts": {"acts": True},
                    "errors": {"errors": True},
                    "grep": {"grep": "hello"},
                    "kind": {"kind": "shell,agent"},
                    "lines": {"lines": 2},
                    "since": {"since": "2026-11-28"},
                    "until": {"until": "2026-11-29"},
                    "invalid_date": {"since": "soon"},
                    "no_match": {"agent": "nobody"},
                    "path": {"path": True},
                }.items():
                    output, errors = io.StringIO(), io.StringIO()
                    with (
                        patch("pcctl.journal.command.default_path", return_value=str(path)),
                        contextlib.redirect_stdout(output),
                        contextlib.redirect_stderr(errors),
                    ):
                        code = journal.main(Namespace(**(defaults | overrides)))
                    results["log"][name] = {
                        "stdout": output.getvalue().replace(folder, "<fixture>"),
                        "stderr": errors.getvalue(),
                        "status": code,
                    }
                tracker = agents.Tracker(
                    scan=lambda known: {"codex:42": {"kind": "codex", "started": NOW}},
                    clock=lambda: NOW + 20,
                    scan_every=0,
                )
                for entry in entries:
                    tracker.apply(entry)
                snapshot = tracker.snapshot()
                results["agents"] = {
                    "snapshot": snapshot,
                    "plain": agents.format_snapshot(snapshot),
                    "color": agents.format_snapshot(snapshot, color=True),
                }
                requests = [
                    {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "initialize",
                        "params": {"protocolVersion": "2025-03-26", "clientInfo": {"name": "fixture"}},
                    },
                    {"jsonrpc": "2.0", "method": "notifications/initialized"},
                    {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                    {"jsonrpc": "2.0", "id": 3, "method": "ping"},
                    {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "missing"}},
                    {"jsonrpc": "2.0", "id": 5, "method": "missing"},
                ]
                output = io.StringIO()
                stdin = io.StringIO("bad json\n" + "\n".join(json.dumps(r) for r in requests) + "\n")
                with (
                    patch.object(config, "load", return_value={}),
                    patch.object(mcp.agent, "detect", return_value=WHO),
                    patch.object(mcp.configuration, "read_headless", return_value=False),
                    patch.object(mcp.Client, "call", return_value={}),
                    patch("sys.stdin", stdin),
                    contextlib.redirect_stdout(output),
                ):
                    status = mcp.Server().run()
                results["stdio"] = {"requests": requests, "stdout": output.getvalue(), "status": status}
                with patch("pcctl.sessionlog.time.time", return_value=NOW):
                    log = sessionlog.SessionLog(
                        "00000000-0000-0000-0000-000000000042", "fixture", "192.0.2.1", root=folder
                    )
                    log.client({"name": "fixture", "version": "1"})
                    log.begin("task")
                    log.call(
                        "task",
                        {"message": "Make a file", "files": [{"name": "a.txt", "content": "hello"}]},
                        {"content": [{"type": "text", "text": "Finished"}]},
                        123,
                    )
                    log.end()
                session = Path(log.dir)
                results["session"] = {
                    str(p.relative_to(session)): p.read_bytes().hex() for p in sorted(session.rglob("*")) if p.is_file()
                }
    finally:
        time.tzset()
    return results


class PcctlContracts(unittest.TestCase):
    def test_legacy_contracts(self):
        actual = json.dumps(capture(), ensure_ascii=False, indent=2) + "\n"
        self.assertEqual(actual, GOLDEN.read_text())


if __name__ == "__main__":
    unittest.main()
