"""Additional daemon wire responses from the original implementation, with synthetic services."""

import contextlib
import io
import struct
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from pcctl import daemon, perf
from pcctl.desktop import Monitor
from tests.test_pcctl_desktop_contracts import fake_daemon
from tests.test_perf import FakeSensors

GOLDEN = Path(__file__).with_name("golden") / "pcctl_daemon_variants.json"


def capture(module=daemon, legacy=False):
    state = fake_daemon(module)
    state.desktop.sess = None
    monitor = Monitor(1, "Fixture-1", "Fixture", 0, 0, 1920, 1080, 1.0, True)
    state.desktop.read_layout.return_value = [monitor]
    state.desktop.choose.return_value = monitor
    state.desktop.monitor_at.return_value = (monitor, 10, 20)
    state.layout_cache = state._layout_cache = (0.0, [])
    state.desktop.screenshot.side_effect = lambda *a: {"data": b"fixture", "width": 2, "height": 1}
    state.desktop.clipboard_get.return_value = {"image": b"fixture", "mime": "image/png"}
    state.recorder.start.return_value = {"id": "r1", "monitor": 1, "limit_s": 5, "path": "/fixture/video.webm"}
    state.recorder.stop.return_value = {"id": "r1", "path": "/fixture/video.webm", "active": False}
    state.recorder.find.return_value = SimpleNamespace(path="/fixture/video.webm")
    state.overlay.supported.return_value = True
    win = {"id": 42, "title": "Fixture", "wm_class": "fixture", "x": 0, "y": 0, "width": 100, "height": 50}
    state.shell.windows.return_value = [win]
    state.shell.find.return_value = win
    state.shell.activate.return_value = True
    state.shell.set_state.return_value = True
    state.shell.move_resize.return_value = True
    state.shell.state.return_value = {"pointer": [1, 2], "focused_window_id": 42, "overview": False, "locked": False}
    sensors = FakeSensors()
    state.perf = perf.PerfSampler(reader=sensors, clock=sensors.clock)
    state.perf.sample_now()
    with tempfile.TemporaryDirectory() as directory:
        output = Path(directory) / "shot.png"
        cases = [
            ("session", {"action": "open"}),
            ("session", {"action": "close"}),
            ("session", {"action": "release"}),
            ("overlay", {"action": "show", "kind": "codex", "monitor": 1}),
            ("overlay", {"action": "hide"}),
            ("screenshot", {"encode": "none"}),
            ("screenshot", {"path": str(output)}),
            ("record", {"action": "start", "agent": {"kind": "codex", "key": "codex:42"}, "seconds": 5}),
            ("record", {"action": "stop", "id": "r1", "frames": 1}),
            ("record", {"action": "frames", "id": "r1"}),
            ("clipboard_get", {}),
            ("windows", {"action": "focus", "id": 42}),
            ("windows", {"action": "move", "id": 42, "x": 0, "y": 0}),
            ("windows", {"action": "maximize", "id": 42}),
            ("windows", {"action": "unsupported", "id": 42}),
            ("perf", {"kind": "snapshot", "top": 1}),
            ("perf", {"kind": "snapshot", "text": False}),
            ("perf", {"kind": "history", "seconds": 40, "points": 2}),
            ("perf", {"kind": "events"}),
            ("perf", {"kind": "changes", "client": "fixture", "force": True}),
            ("hook", {"event": "session-start", "client": "fixture"}),
            (
                "actions",
                {
                    "steps": [
                        {"op": "move", "x": 10, "y": 20, "monitor": 1},
                        {"op": "drag", "path": [[10, 20], [30, 40]], "monitor": 1},
                        {"op": "scroll", "dx": 2, "dy": -1},
                        {"op": "key", "keys": "Return"},
                        {"op": "wait", "ms": 1},
                        {"op": "keydown", "key": "a"},
                        {"op": "keyup", "key": "a"},
                        {"op": "mousedown"},
                        {"op": "mouseup"},
                        {"op": "release_all"},
                    ]
                },
            ),
        ]
        glib = SimpleNamespace(Error=RuntimeError, idle_add=Mock())
        frames_module = module if legacy else module.screens
        frames_fixture = lambda *a: {
            "path": "/fixture/video.webm",
            "duration": 5,
            "frames": [{"t": 2, "data": b"fixture"}],
        }
        with contextlib.ExitStack() as stack:
            if legacy:
                stack.enter_context(patch.object(module, "GLib", glib))
            else:
                stack.enter_context(patch.object(module.transport, "import_module", return_value=glib))
                stack.enter_context(patch.object(module.status, "import_module", return_value=glib))
            stack.enter_context(patch.object(frames_module, "video_frames", side_effect=frames_fixture))
            stack.enter_context(patch.object(module.time, "monotonic", return_value=1000))
            stack.enter_context(patch.object(module.time, "sleep"))
            results = [
                {"request": [method, params], "response": state.handle({"id": i, "method": method, "params": params})}
                for i, (method, params) in enumerate(cases)
            ]
        return json.loads(
            json.dumps({"results": results, "screenshot": output.read_bytes().hex()}).replace(directory, "<fixture>")
        )


def stream_bytes(module=daemon, legacy=False):
    state = fake_daemon(module)
    state.desktop.clipboard_get.return_value = {"text": "caffè"}
    state.loop = Mock()
    requests = (
        b'  \ninvalid json\n[]\n{"id":1,"method":"ping"}\n'
        b'{"id":2,"method":"missing"}\n{"id":3,"method":"session","params":{"unexpected":true}}\n'
        b'{"id":4,"method":"clipboard_get"}\n'
    )
    handlers = []
    answers = []

    class MemoryServer:
        def __init__(self, address, handler):
            handlers.append(handler)

        def serve_forever(self):
            pass

    def drive():
        handler = handlers[0].__new__(handlers[0])
        handler.request = Mock()
        handler.request.getsockopt.return_value = struct.pack("3i", 42, 1000, 1000)
        handler.rfile = io.BytesIO(requests)
        handler.wfile = io.BytesIO()
        handler.handle()
        answers.append(handler.wfile.getvalue().decode())

    state.loop.run.side_effect = drive
    glib = Mock(Error=RuntimeError, PRIORITY_DEFAULT=0)
    transport = module if legacy else module.transport
    with tempfile.TemporaryDirectory() as folder, contextlib.ExitStack() as stack:
        socket_path = Path(folder) / "daemon.sock"
        state.settings = SimpleNamespace(socket=socket_path)
        if legacy:
            stack.enter_context(patch.object(module.config, "SOCKET", str(socket_path)))
            stack.enter_context(patch.object(module, "GLib", glib))
        else:
            stack.enter_context(patch.object(transport, "import_module", return_value=glib))
        stack.enter_context(patch.object(transport.socketserver, "UnixStreamServer", MemoryServer))
        stack.enter_context(patch.object(transport.threading, "Thread"))
        stack.enter_context(patch.object(transport, "log"))
        stack.enter_context(patch.object(module.os, "getpid", return_value=42))
        status = state.serve()
    return {"request": requests.decode(), "stdout": answers[0], "status": status}


class DaemonVariants(unittest.TestCase):
    def test_rpc_variants_match(self):
        self.assertEqual(
            json.dumps({"variants": capture(), "stream": stream_bytes()}, indent=2, ensure_ascii=False) + "\n",
            GOLDEN.read_text(),
        )
