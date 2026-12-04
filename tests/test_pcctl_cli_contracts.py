"""Byte-for-byte CLI request and output contract using an in-memory client."""

import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from pcctl import agent, cli
from pcctl.cli import requests
from pcctl.client import DaemonError, DaemonUnavailable

GOLDEN = Path(__file__).with_name("golden") / "pcctl_cli.json"


class FakeClient:
    def __init__(self, name, autostart=True):
        self.name, self.autostart = name, autostart
        self.agent = None
        self.calls = []

    def call(self, method, **params):
        self.calls.append([method, params])
        if method == "screenshot":
            return {"path": params["path"], "width": 12, "height": 8, "monitors": []}
        if method == "actions":
            return {"results": [{"pasted": 2}]}
        if method == "clipboard_get":
            return {"text": "fixture clipboard"}
        if method == "windows":
            win = {"id": 42, "title": "Fixture", "wm_class": "fixture", "x": 0, "y": 0, "width": 100, "height": 50}
            if params["action"] == "list":
                return {"windows": [win], "state": {}}
            return {"window": win, "note": "fixture note"}
        if method == "perf":
            if params["kind"] == "snapshot":
                return {"snapshot": {"cpu": {"pct": 12}}, "text": "fixture CPU 12%"}
            if params["kind"] == "history":
                return {"ts": [], "interval_s": 2}
            return {"events": []}
        if method == "record":
            if params["action"] == "frames":
                return {"frames": [{"t": 2.5, "data": "Zml4dHVyZQ=="}]}
            if params["action"] == "status":
                return {"active": [], "finished": [], "directory": "/fixture/videos"}
            return {"id": "r1", "path": params.get("path") or "/fixture/video.webm"}
        if method == "agents":
            return {"agents": []}
        if method == "monitors":
            return [{"index": 1, "connector": "Fixture-1"}]
        if method == "session" and params["action"] == "release":
            raise DaemonError("fixture failure")
        if method == "shutdown":
            raise DaemonUnavailable("fixture absent")
        return {"ok": True}


def capture(implementation=cli, request_module=requests):
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        cases = [
            ["screenshot", "-o", str(root / "shot.jpg"), "-m", "1", "--native", "--wait", "10"],
            ["shot", "-o", str(root / "shot.png"), "--region", "0", "0", "100", "200", "--max-side", "64"],
            ["click", "1", "2", "--global", "--mods", "shift"],
            ["move", "3", "4", "-m", "DP-1", "--duration", "700"],
            ["drag", "1", "2", "3", "4", "--global"],
            ["scroll", "left", "5", "--at", "10", "20"],
            ["type", "fixture", "--enter", "--paste"],
            ["type"],
            ["key", "ctrl+a", "Return", "-n", "2"],
            ["clipboard", "get"],
            ["clip", "set", "fixture"],
            ["clipboard", "set"],
            ["windows", "--json"],
            ["win", "focus", "--id", "42"],
            ["perf"],
            ["perf", "--json", "--top", "1"],
            ["perf", "--history", "60", "--json"],
            ["perf", "--events"],
            ["record", "start", "--mp4", "-o", str(root / "fixture.mp4"), "-t", "5"],
            ["record", "stop", "r1"],
            ["record", "status"],
            ["record", "frames", "r1", "-o", str(root / "frames"), "-n", "1"],
            ["agents", "--json"],
            ["agents"],
            ["monitors"],
            ["status"],
            ["session", "status"],
            ["session", "release"],
            ["overlay", "show", "codex", "-m", "1"],
            ["stop"],
        ]
        outputs = []
        with (
            patch.dict(os.environ, {"XDG_RUNTIME_DIR": folder, "NO_COLOR": "1"}),
            patch.object(agent, "detect", return_value={"kind": "codex", "key": "codex:42"}),
        ):
            for args in cases:
                output, errors = io.StringIO(), io.StringIO()
                client = FakeClient("cli")
                with (
                    patch.object(request_module, "Client", side_effect=lambda name, autostart=True: client) as make,
                    patch("sys.stdin", io.StringIO("fixture stdin")),
                    contextlib.redirect_stdout(output),
                    contextlib.redirect_stderr(errors),
                ):
                    status = implementation.main(args)
                outputs.append(
                    {
                        "args": args,
                        "client": [make.call_args.args, make.call_args.kwargs, client.agent],
                        "calls": client.calls,
                        "status": status,
                        "stdout": output.getvalue(),
                        "stderr": errors.getvalue(),
                    }
                )
        files = {
            str(path.relative_to(root)): path.read_bytes().hex() for path in sorted(root.rglob("*")) if path.is_file()
        }
    return json.loads(json.dumps({"commands": outputs, "files": files}).replace(folder, "<fixture>"))


class CliContracts(unittest.TestCase):
    def test_cli_contract(self):
        self.assertEqual(json.dumps(capture(), indent=2, ensure_ascii=False) + "\n", GOLDEN.read_text())


class PerfWatchTest(unittest.TestCase):
    def test_ctrl_c_ends_the_watch_quietly(self):
        client = FakeClient("cli")
        output, errors = io.StringIO(), io.StringIO()
        with (
            patch.dict(os.environ, {"NO_COLOR": "1"}),
            patch.object(agent, "detect", return_value={"kind": "codex", "key": "codex:42"}),
            patch.object(requests, "Client", side_effect=lambda name, autostart=True: client),
            patch.object(requests, "time", Mock(**{"sleep.side_effect": KeyboardInterrupt})),
            contextlib.redirect_stdout(output),
            contextlib.redirect_stderr(errors),
        ):
            status = cli.main(["perf", "--watch"])
        self.assertEqual((status, output.getvalue(), errors.getvalue()), (0, "fixture CPU 12%\n", ""))
