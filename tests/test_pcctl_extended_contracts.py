"""Additional legacy byte-level contracts, using only fixture files and in-memory transports."""

import contextlib
import email.message
import io
import json
import os
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from urllib import request

from pcctl import activity, gateway, hook, journal, mcp, tasks

GOLDEN = Path(__file__).with_name("golden") / "pcctl_extended.json"
NOW = 1795889555.0
SID = "00000000-0000-0000-0000-000000000042"
KEY = "fixture-00000000000000000000"


def rotation(root):
    path = root / "rotated.jsonl"
    writer = journal.Journal({"journal_max_mb": 0.01, "journal_keep": 2}, path=str(path))
    for number in range(32):
        writer.write({"t": number, "op": "shell", "d": {"cmd": "example", "detail": "é" * 600}})
    return {Path(name).name: Path(name).read_text() for name in journal.files(str(path))}


def offline_hooks(root):
    # Patch the legacy and package targets separately; both use the same fixture values.
    path = root / "activity.jsonl"
    results = []
    with contextlib.ExitStack() as stack:
        if hasattr(hook, "ask"):
            stack.enter_context(patch.object(hook, "ask", side_effect=OSError("fixture unavailable")))
            stack.enter_context(
                patch.object(
                    hook.config,
                    "path_values",
                    return_value={
                        "STATE_DIR": str(root),
                        "SOCKET": str(root / "daemon.sock"),
                        "CONFIG_FILE": str(root / "config.json"),
                    },
                )
            )
        else:
            stack.enter_context(patch.object(hook, "_ask", side_effect=OSError("fixture unavailable")))
            stack.enter_context(patch.object(hook.config, "STATE_DIR", str(root)))
            stack.enter_context(patch.object(journal, "FILE", str(path)))
        stack.enter_context(patch.object(hook.config, "load", return_value={}))
        stack.enter_context(patch.object(hook.agent_mod, "detect", return_value={"kind": "codex", "key": "codex:42"}))
        stack.enter_context(patch.object(activity.time, "time", return_value=NOW))
        for event, raw in (
            ("pre-tool", '{"session_id":"s","tool_name":"Bash","tool_input":{"command":"printf hello"}}'),
            (
                "post-tool",
                '{"session_id":"s","tool_name":"Bash","tool_input":{"command":"printf hello"},"duration_ms":100}',
            ),
            ("prompt", '{"session_id":"s","prompt":"Review the file"}'),
            ("post-tool", "malformed JSON"),
            ("unknown", "{}"),
            ("prompt", "[]"),
        ):
            output = io.StringIO()
            with patch("sys.stdin", io.StringIO(raw)), contextlib.redirect_stdout(output):
                code = hook.main([event])
            results.append({"event": event, "input": raw, "stdout": output.getvalue(), "status": code})
    return {"hooks": results, "journal": path.read_text()}


class DesktopDaemon:
    def __init__(self, name=None, **options):
        self.name = name
        self.agent = None
        self.calls = []

    def call(self, method, **params):
        self.calls.append([method, params])
        if method == "screenshot":
            return {
                "mime": "image/png",
                "data": "aGk=",
                "width": 100,
                "height": 50,
                "monitor": 0,
                "region": [0, 0, 200, 100],
                "sx": 2.0,
                "sy": 2.0,
                "monitor_size": [200, 100],
                "monitors": [{"index": 0, "connector": "Fixture-0", "width": 200, "height": 100, "primary": True}],
            }
        if method == "actions":
            return {"results": [{}]}
        if method == "perf":
            return {"text": "fixture telemetry"}
        if method == "clipboard_get":
            return {"text": "fixture clipboard"}
        return {}

    def close(self):
        pass


def desktop_stdio():
    messages = [
        ("screenshot", {}),
        ("click", {"x": 10, "y": 20, "view": "v1", "screenshot": False}),
        ("clipboard", {"action": "get"}),
        ("perf", {}),
        ("click", {"x": 1000, "y": 20, "view": "v1", "screenshot": False}),
    ]
    requests = [
        {"jsonrpc": "2.0", "id": n, "method": "tools/call", "params": {"name": name, "arguments": args}}
        for n, (name, args) in enumerate(messages, 1)
    ]
    stream = io.StringIO("\n".join(json.dumps(doc) for doc in requests) + "\n")
    output = io.StringIO()
    with contextlib.ExitStack() as stack:
        if hasattr(mcp, "stdio"):
            stack.enter_context(patch.object(mcp.stdio, "Client", DesktopDaemon))
            stack.enter_context(patch.object(mcp.configuration, "read_headless", return_value=False))
        else:
            stack.enter_context(patch.object(mcp, "Client", DesktopDaemon))
            stack.enter_context(patch.object(mcp, "HEADLESS", False))
        stack.enter_context(
            patch.object(mcp.config, "load", return_value={"feedback_screenshot": False, "stable_max_ms": 1800})
        )
        stack.enter_context(patch.object(mcp.agent, "detect", return_value={"kind": "codex", "key": "codex:42"}))
        stack.enter_context(patch("sys.stdin", stream))
        stack.enter_context(contextlib.redirect_stdout(output))
        server = mcp.Server()
        status = server.run()
    return {"requests": requests, "daemon_calls": server.daemon.calls, "stdout": output.getvalue(), "status": status}


class Response:
    def __init__(self, body, headers=None):
        self.body = body
        self.headers = headers or {}

    def __enter__(self):
        return self

    def __exit__(self, *unused_args):
        pass

    def read(self):
        return self.body


def forwarding(root):
    requests = []

    def urlopen(req, timeout):
        requests.append(
            {
                "url": req.full_url,
                "method": req.get_method(),
                "headers": dict(req.header_items()),
                "body": req.data.decode() if req.data else None,
                "timeout": timeout,
            }
        )
        if req.full_url.endswith("/session"):
            return Response(
                json.dumps({"url": "http://worker.invalid", "key": KEY, "container": "fixture-worker"}).encode()
            )
        if "/files/" in req.full_url:
            return Response(b"fixture file")
        doc = json.loads(req.data)
        if doc["method"] == "initialize":
            return Response(b'{"result":{}}', {"Mcp-Session-Id": "fixture-session"})
        if doc["method"] == "notifications/initialized":
            return Response(b"")
        return Response(b'{"result":{"content":[{"type":"text","text":"fixture answer"}],"isError":false}}')

    token_file = root / "launcher-token"
    token_file.write_text(KEY)
    with contextlib.ExitStack() as stack:
        stack.enter_context(patch.object(request, "urlopen", side_effect=urlopen))
        if hasattr(tasks, "configuration"):
            settings = replace(
                tasks.configuration.read(), launcher_url="http://launcher.invalid", launcher_token_file=str(token_file)
            )
            stack.enter_context(patch.object(tasks.configuration, "read", return_value=settings))
        else:
            stack.enter_context(patch.object(tasks, "LAUNCHER", "http://launcher.invalid"))
            stack.enter_context(patch.object(tasks, "LAUNCHER_TOKEN_FILE", str(token_file)))
        info = tasks.launcher("POST", "/session", {"session": SID}, timeout=300)
        remote = gateway.Remote(info, "/s/" + SID)
        result = remote.call("perf", {"detail": "now"}, {"name": "fixture"}, ("https", "fixture.example"))
        artifact = remote.fetch("/work/result.txt").decode()
    return {"requests": requests, "result": result, "file": artifact}


def task_reply(root):
    folder = root / "tasks" / "t-20261128-191235-abcd"
    (folder / "out").mkdir(parents=True)
    meta = {
        "id": folder.name,
        "agent": "claude",
        "model": None,
        "created": NOW,
        "session": SID,
        "turns": [{"n": 1, "message": "Review the file", "files_in": [], "started": NOW}],
    }
    (folder / "task.json").write_text(json.dumps(meta))
    (folder / "turn-1.exit").write_text("0\n")
    (folder / "turn-1.out").write_text(json.dumps({"type": "result", "result": "Finished", "session_id": SID}) + "\n")
    (folder / "out" / "answer.txt").write_text("fixture answer\n")
    with contextlib.ExitStack() as stack:
        stack.enter_context(patch.object(gateway.time, "time", return_value=NOW))
        if hasattr(gateway, "session"):
            stack.enter_context(patch.object(gateway.session, "LockedClient", DesktopDaemon))
            config = gateway.configuration.read()
            settings = replace(
                config,
                home=root,
                sessions_dir=root / "sessions",
                tasks=replace(config.tasks, root=root / "tasks", limits=root / "limits.jsonl", launcher_url=""),
            )
            server = gateway.RemoteServer(SID, "fixture", "192.0.2.1", settings=settings)
        else:
            stack.enter_context(patch.object(gateway, "LockedClient", DesktopDaemon))
            stack.enter_context(patch.object(gateway, "HOME", str(root)))
            stack.enter_context(patch.object(gateway.sessionlog, "ROOT", str(root / "sessions")))
            stack.enter_context(patch.object(tasks, "ROOT", str(root / "tasks")))
            stack.enter_context(patch.object(tasks, "LAUNCHER", ""))
            server = gateway.RemoteServer(SID, "fixture", "192.0.2.1")
        server.base_url = "https://fixture.example"
        result = server.tool_task({"action": "result", "id": folder.name, "wait_s": 0})
    return result


def relay(root):
    calls = []

    class RelayResponse:
        status = 206

        def __init__(self):
            self.body = io.BytesIO(b"abc")

        def read(self, amount):
            return self.body.read(amount)

        def getheader(self, name):
            return {
                "Content-Type": "text/plain",
                "Content-Length": "3",
                "Content-Range": "bytes 1-3/5",
                "Accept-Ranges": "bytes",
            }.get(name)

    class Connection:
        def __init__(self, host, port, timeout):
            calls.append(["connect", host, port, timeout])

        def putrequest(self, method, path, **options):
            calls.append(["request", method, path, options])

        def putheader(self, name, value):
            calls.append(["header", name, value])

        def endheaders(self):
            calls.append(["endheaders"])

        def getresponse(self):
            return RelayResponse()

        def close(self):
            calls.append(["close"])

    with contextlib.ExitStack() as stack:
        stack.enter_context(patch("http.client.HTTPConnection", Connection))
        stack.enter_context(patch.object(gateway.time, "time", return_value=NOW))
        stack.enter_context(contextlib.redirect_stderr(io.StringIO()))
        if hasattr(gateway, "session"):
            stack.enter_context(patch.object(gateway.session, "LockedClient", DesktopDaemon))
            settings = replace(gateway.configuration.read(), home=root, sessions_dir=root / "relay-sessions")
            gw = gateway.Gateway({KEY: "fixture"}, settings=settings)
            session = gateway.RemoteServer(SID, "fixture", "192.0.2.1", settings=settings)
        else:
            stack.enter_context(patch.object(gateway, "LockedClient", DesktopDaemon))
            stack.enter_context(patch.object(gateway.sessionlog, "ROOT", str(root / "relay-sessions")))
            gw = gateway.Gateway({KEY: "fixture"})
            session = gateway.RemoteServer(SID, "fixture", "192.0.2.1")
        session.remote = gateway.Remote({"url": "http://worker.invalid:8765", "key": KEY}, "/s/" + SID)
        gw.sessions[SID] = session
        handler = gateway.make_handler(gw)
        h = object.__new__(handler)
        h.path = f"/s/{SID}/files/home/result.txt?fixture=yes"
        h.command = "GET"
        h.request_version = "HTTP/1.1"
        h.requestline = f"GET {h.path} HTTP/1.1"
        h.client_address = ("192.0.2.1", 1000)
        h.close_connection = False
        h.headers = email.message.Message()
        h.headers["Authorization"] = "Bearer " + KEY
        h.headers["Range"] = "bytes=1-3"
        h.rfile, h.wfile = io.BytesIO(), io.BytesIO()
        h.do_GET()
        response = h.wfile.getvalue().decode()
    return {"forwarded": calls, "response": response}


def log_follow(root):
    from argparse import Namespace

    path = root / "follow.jsonl"
    entry = {"t": NOW, "op": "shell", "d": {"cmd": "initial"}}
    later = {"t": NOW + 1, "op": "shell", "d": {"cmd": "later"}}
    writer = journal.Journal({}, path=str(path))
    writer.write(entry)
    output = io.StringIO()
    args = Namespace(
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
        follow=True,
    )
    with contextlib.ExitStack() as stack:
        if hasattr(journal, "command"):
            stack.enter_context(patch.object(journal.command, "default_path", return_value=str(path)))
            stack.enter_context(patch.object(journal.command, "follow", return_value=iter([later])))
        else:
            stack.enter_context(patch.object(journal, "FILE", str(path)))
            stack.enter_context(patch.object(journal, "follow", return_value=iter([later])))
        stack.enter_context(contextlib.redirect_stdout(output))
        status = journal.main(args)
    return {"stdout": output.getvalue(), "status": status}


def capture():
    try:
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.dict(os.environ, {"TZ": "UTC", "PCCTL_FEEDBACK_SCREENSHOT": "0"}),
        ):
            time.tzset()
            root = Path(folder)
            return {
                "rotation": rotation(root),
                "offline_hooks": offline_hooks(root),
                "desktop_stdio": desktop_stdio(),
                "forwarding": forwarding(root),
                "task_reply": task_reply(root),
                "relay": relay(root),
                "log_follow": log_follow(root),
            }
    finally:
        time.tzset()


class ExtendedContracts(unittest.TestCase):
    def test_legacy_extended_contracts(self):
        self.assertEqual(json.dumps(capture(), indent=2, ensure_ascii=False) + "\n", GOLDEN.read_text())
