"""Legacy HTTP response and task folder contracts with synthetic transports."""

import contextlib
from dataclasses import replace
import email.message
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from pcctl import gateway, tasks, taskview

GOLDEN = Path(__file__).with_name("golden") / "pcctl_remote.json"
NOW = 1795889555.0
SID = "00000000-0000-0000-0000-000000000042"
KEY = "fixture-00000000000000000000"


class Daemon:
    def __init__(self, name=None, **options):
        self.name = name
        self.agent = None

    def call(self, method, **params):
        return {}

    def close(self):
        pass


def capture_http(root):
    with (
        patch.dict(os.environ, {"PCCTL_FEEDBACK_SCREENSHOT": "1"}),
        patch.object(gateway.http, "Client", Daemon),
        patch.object(gateway.session, "LockedClient", Daemon),
        patch("pcctl.mcp.configuration.read_headless", return_value=False),
        patch("pcctl.mcp.config.load", return_value={}),
        patch("pcctl.mcp.agent.detect", return_value=None),
        patch.object(gateway.uuid, "uuid4", return_value=SID),
        patch.object(gateway.time, "time", return_value=NOW),
        patch.object(gateway.time, "sleep"),
        contextlib.redirect_stderr(io.StringIO()),
    ):
        gw = gateway.Gateway(
            {KEY: "fixture"},
            containers=False,
            settings=replace(gateway.configuration.read(), home=root, sessions_dir=root / "sessions"),
        )
        handler = gateway.make_handler(gw)

        def http(method, path, payload=b"", authorized=True, session=False, extra=None):
            h = object.__new__(handler)
            h.path, h.command = path, method
            h.request_version = "HTTP/1.1"
            h.requestline = f"{method} {path} HTTP/1.1"
            h.client_address = ("192.0.2.1", 12345)
            h.close_connection = False
            h.headers = email.message.Message()
            h.headers["Host"] = "fixture.example"
            if authorized:
                h.headers["Authorization"] = "Bearer " + KEY
            if session:
                h.headers["Mcp-Session-Id"] = SID
            h.headers["Content-Length"] = str(len(payload))
            for k, v in (extra or {}).items():
                h.headers[k] = v
            h.rfile, h.wfile = io.BytesIO(payload), io.BytesIO()
            getattr(h, "do_" + method)()
            return h.wfile.getvalue().decode().replace(str(root), "<fixture>")

        def rpc(method, params=None, session=True):
            request = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
            return http("POST", "/mcp", json.dumps(request).encode(), session=session)

        return {
            "health": http("GET", "/healthz", authorized=False),
            "unauthorized": http("GET", "/mcp", authorized=False),
            "get_mcp": http("GET", "/mcp"),
            "unknown_session": rpc("ping"),
            "initialize": rpc(
                "initialize", {"protocolVersion": "2025-06-18", "clientInfo": {"name": "fixture"}}, session=False
            ),
            "tools": rpc("tools/list"),
            "parse_error": http("POST", "/mcp", b"bad JSON", session=True),
            "ping": rpc("ping"),
            "upload": http("PUT", "/files/home/example.txt", b"hello"),
            "download": http("GET", "/files/home/example.txt"),
            "range": http("GET", "/files/home/example.txt", extra={"Range": "bytes=1-3"}),
            "head": http("HEAD", "/files/home/example.txt"),
            "missing": http("GET", "/files/home/missing.txt"),
            "unknown_relay": http("GET", "/s/invalid/files/home/example.txt"),
            "delete": http("DELETE", "/mcp", session=True),
        }


def capture_task(root):
    settings = replace(tasks.configuration.read(), root=root / "tasks", limits=root / "limits.jsonl", launcher_url="")
    with (
        patch.object(tasks.configuration, "read", return_value=settings),
        patch.object(tasks.time, "time", return_value=NOW),
        patch.object(tasks.time, "strftime", return_value="t-20261128-191235-"),
        patch.object(tasks.secrets, "token_hex", return_value="abcd"),
        patch.object(tasks.uuid, "uuid4", return_value=SID),
        patch.object(taskview, "open_window"),
        patch.object(tasks.subprocess, "Popen", return_value=SimpleNamespace(pid=42)) as popen,
        patch("pcctl.tasks.execution.process_start", return_value=123),
    ):
        directory, meta, _ = tasks.create(
            "claude", "Make a report", [{"name": "note.txt", "content": "hello"}], "fixture", {}, "tester"
        )
        path = Path(directory)
        # The mock stands in for the agent process writing completed turn files.
        (path / "turn-1.out").write_text(
            '{"type":"result","result":"Finished","session_id":"' + SID + '","total_cost_usd":0.01}\n'
        )
        (path / "turn-1.err").write_text("")
        (path / "turn-1.exit").write_text("0\n")
        (path / "out" / "answer.txt").write_text("done\n")
        view = io.StringIO()
        with patch.dict(os.environ, {"COLUMNS": "100", "LINES": "30"}), contextlib.redirect_stdout(view):
            taskview.follow(directory, 1, linger=0, poll=0)
        return {
            "argv": [arg.replace(str(root), "<fixture>") for arg in popen.call_args.args[0]],
            "codex_start": tasks.command({"agent": "codex", "model": "fixture", "session": SID}, 1, directory).replace(
                str(root), "<fixture>"
            ),
            "codex_reply": tasks.command({"agent": "codex", "model": "fixture", "session": SID}, 2, directory).replace(
                str(root), "<fixture>"
            ),
            "result": tasks.turn_result(directory, meta, 1),
            "summary": tasks.summary(directory, meta),
            "task_view": view.getvalue(),
            "files": {
                str(p.relative_to(path)): p.read_text().replace(str(root), "<fixture>")
                for p in sorted(path.rglob("*"))
                if p.is_file()
            },
        }


def capture():
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        return {"http": capture_http(root), "task": capture_task(root)}


class RemoteContracts(unittest.TestCase):
    def test_legacy_remote_contracts(self):
        self.assertEqual(json.dumps(capture(), indent=2, ensure_ascii=False) + "\n", GOLDEN.read_text())
