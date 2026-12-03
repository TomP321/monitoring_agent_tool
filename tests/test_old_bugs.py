"""Regression tests for desktop-independent robustness bugs."""

import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch


class ClientTest(unittest.TestCase):
    def test_failed_connect_closes_socket(self) -> None:
        from pcctl.client import connect

        sock = Mock()
        sock.connect.side_effect = OSError("fixture unavailable")
        with patch("pcctl.client.socket.socket", return_value=sock):
            with self.assertRaises(OSError):
                connect(1)
        sock.close.assert_called_once_with()


class HttpParamsTest(unittest.TestCase):
    def test_malformed_params_returns_rpc_error(self) -> None:
        from pcctl.gateway.session import RemoteServer
        from pcctl.gateway.http import make_handler
        import email.message
        import json
        import threading

        session = object.__new__(RemoteServer)
        session.lock = threading.Lock()
        session.sid = "fixture"
        gateway = Mock()
        gateway.authenticate.return_value = "fixture"
        gateway.session.return_value = session
        handler = make_handler(gateway)
        for params in ("invalid", {"name": []}):
            with self.subTest(params=params):
                payload = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params}).encode()
                request = object.__new__(handler)
                request.path = "/mcp"
                request.command = "POST"
                request.request_version = "HTTP/1.1"
                request.requestline = "POST /mcp HTTP/1.1"
                request.client_address = ("fixture", 1234)
                request.headers = email.message.Message()
                request.headers["Content-Length"] = str(len(payload))
                request.rfile = io.BytesIO(payload)
                request.wfile = io.BytesIO()
                with contextlib.redirect_stderr(io.StringIO()):
                    request.do_POST()
                response = json.loads(request.wfile.getvalue().split(b"\r\n\r\n", 1)[1])
                self.assertEqual(response["id"], 1)
                self.assertIn("error", response)


class JournalFollowTest(unittest.TestCase):
    def test_follow_drains_old_file_after_rotation_detected(self) -> None:
        from pcctl.journal.reading import follow

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "activity.jsonl"
            path.write_text('{"t": 0, "op": "key"}\n')
            stream = follow(path)
            self.addCleanup(stream.close)

            def append() -> None:
                with path.open("a") as output:
                    output.write('{"t": 1, "op": "key"}\n')

            with patch("pcctl.journal.reading.time.sleep", side_effect=lambda unused_poll: append()):
                self.assertEqual(next(stream)["t"], 1)

            original_open = Path.open
            rotated = False

            def rotate(file: Path, mode: str = "r", **kwargs: object) -> object:
                nonlocal rotated
                if file == path and mode == "r" and not rotated:
                    rotated = True
                    with original_open(path, "a") as output:
                        output.write('{"t": 2, "op": "key"}\n')
                    path.rename(path.with_suffix(".1"))
                    path.write_text('{"t": 3, "op": "key"}\n')
                return original_open(file, mode, **kwargs)

            with (
                patch.object(Path, "open", rotate),
                patch("pcctl.journal.reading.time.sleep", side_effect=AssertionError("replacement was not opened")),
            ):
                self.assertEqual(next(stream)["t"], 2)
                self.assertEqual(next(stream)["t"], 3)

    def test_follow_holds_replacement_across_second_rotation(self) -> None:
        from pcctl.journal.reading import follow

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "activity.jsonl"
            path.write_text('{"t": 0, "op": "key"}\n')
            stream = follow(path)
            self.addCleanup(stream.close)

            def append(unused_poll: float) -> None:
                with path.open("a") as output:
                    output.write('{"t": 1, "op": "key"}\n')

            with patch("pcctl.journal.reading.time.sleep", side_effect=append):
                self.assertEqual(next(stream)["t"], 1)
            path.rename(path.with_suffix(".1"))
            path.write_text('{"t": 2, "op": "key"}\n')
            original = os.fstat
            rotated = False

            def rotate(fd: int) -> os.stat_result:
                nonlocal rotated
                if not rotated:
                    rotated = True
                    path.with_suffix(".1").rename(path.with_suffix(".2"))
                    path.rename(path.with_suffix(".1"))
                    path.write_text('{"t": 3, "op": "key"}\n')
                return original(fd)

            with patch("pcctl.journal.reading.os.fstat", side_effect=rotate):
                self.assertEqual(next(stream)["t"], 2)
                self.assertEqual(next(stream)["t"], 3)


class TaskIdentityTest(unittest.TestCase):
    def test_local_turn_checks_process_start_time(self) -> None:
        from pcctl.tasks import configuration, execution, results, storage
        from dataclasses import replace

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings = replace(configuration.read(), root=root, launcher_url="")
            pid = 42
            stat_path = Path(f"/proc/{pid}/stat")
            start_ticks = 123
            read_bytes = Path.read_bytes

            def read_stat(path: Path) -> bytes:
                if path == stat_path:
                    return (f"{pid} (name with ) spaces) S " + "0 " * 18 + f"{start_ticks} 0 0").encode()
                return read_bytes(path)

            with (
                patch.object(Path, "read_bytes", read_stat),
                patch.object(execution.subprocess, "Popen", return_value=Mock(pid=pid)),
                patch("pcctl.taskview.open_window"),
                patch.object(results.os, "kill"),
            ):
                folder, meta, unused_proc = execution.create("claude", "fixture", [], None, {}, settings=settings)
                self.assertTrue(results.state(folder, meta, settings=settings)["running"])
                start_ticks = 456
                self.assertEqual(
                    results.state(folder, storage.load(folder), settings=settings),
                    {"turn": 1, "running": False, "lost": True},
                )
                self.assertEqual(meta["turns"][0]["pid_start"], 123)


class CastTest(unittest.TestCase):
    def test_cast_restores_terminal_dimensions_even_after_error(self) -> None:
        from pcctl.taskview.casting import cast

        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {"COLUMNS": "80"}, clear=True):
            path = Path(directory) / "turn.cast"

            def failing_follow(*args: object) -> int:
                self.assertEqual(os.environ["COLUMNS"], "120")
                self.assertEqual(os.environ["LINES"], "40")
                raise RuntimeError("fixture")

            with patch("pcctl.taskview.casting.follow", side_effect=failing_follow):
                with self.assertRaises(RuntimeError):
                    cast(directory, 1, path)
            self.assertEqual(os.environ["COLUMNS"], "80")
            self.assertNotIn("LINES", os.environ)


class EnsureCheckTest(unittest.TestCase):
    def test_check_does_not_create_state_directory(self) -> None:
        from dataclasses import replace
        from pcctl.ensure import command

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state"
            settings = command.load()
            settings = replace(settings, base=replace(settings.base, state_dir=path))
            with contextlib.ExitStack() as stack:
                for step in (
                    "ensure_link",
                    "ensure_systemd",
                    "ensure_claude",
                    "ensure_codex",
                    "ensure_extension",
                    "ensure_launcher",
                ):
                    stack.enter_context(patch.object(command, step))
                command.run(settings, check=True)
            self.assertFalse(path.exists())


class HookHelpTest(unittest.TestCase):
    def test_hook_fast_path_prints_usage(self) -> None:
        import subprocess
        import sys

        launcher = Path(__file__).resolve().parents[1] / "bin" / "pcctl"
        for option in ("--help", "-h"):
            with self.subTest(option=option):
                result = subprocess.run(
                    [sys.executable, str(launcher), "hook", option],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    check=True,
                )
                self.assertIn("usage: pcctl hook", result.stdout)
                self.assertIn("pre-tool", result.stdout)
                self.assertIn("post-tool", result.stdout)


class PerfSensorTest(unittest.TestCase):
    def test_failed_gpu_sensor_keeps_sampling_memory(self) -> None:
        from pcctl.perf import PerfSampler, reader, sampling

        sensors = object.__new__(reader.LinuxReader)
        sensors.cpu_ticks = {}
        sensors.proc_time = 0
        sensors.proc_interval = 0
        sensors.temperatures = {}
        sensors.frequencies = []
        sensors.top_cpu = []
        sensors.top_mem = []
        sensors.gpu_reader = Mock()
        sensors.gpu_reader.read.side_effect = [RuntimeError("fixture"), ([], {})]
        memory = {"total_mb": 10, "used_mb": 5, "avail_mb": 5, "pct": 50, "swap_used_mb": 0, "swap_total_mb": 0}
        sampler = PerfSampler(reader=sensors)
        waits = 0

        def stop_after_two(unused_interval: float) -> None:
            nonlocal waits
            waits += 1
            if waits == 2:
                sampler.stop_event.set()

        with (
            patch.object(reader.linux, "cpu_ticks", return_value={}),
            patch.object(reader.linux, "read", return_value=b"0"),
            patch.object(reader.linux, "cpu_frequency", return_value=1000),
            patch.object(reader.linux, "memory", return_value=memory) as read_memory,
            patch.object(sensors, "scan_processes"),
            patch.object(sampler.stop_event, "wait", side_effect=stop_after_two),
            contextlib.redirect_stderr(io.StringIO()) as stderr,
        ):
            sampling.run(sampler)
        self.assertEqual(sampler.latest["mem"], memory)
        self.assertEqual(sampler.latest["gpus"], [])
        self.assertEqual(read_memory.call_count, 2)
        self.assertEqual(len(stderr.getvalue().splitlines()), 1)
        self.assertIn("gpu", stderr.getvalue().lower())


class RecorderAndOverlayTest(unittest.TestCase):
    def test_recorder_bus_failure_finalizes_recording(self) -> None:
        from pcctl.recorder import pipeline

        recorder = Mock()
        recording = Mock(t0=1.0, limit_s=10)
        recording.pipeline.get_bus.side_effect = RuntimeError("fixture")
        with patch.object(pipeline, "gst_module"), patch.object(pipeline, "finish") as finish:
            pipeline.watch_recording(recorder, recording)
        finish.assert_called_once_with(recorder, recording, "error", "RuntimeError('fixture')")

    def test_overlay_refresh_failure_preserves_dispatch_reply(self) -> None:
        from pcctl.daemon import transport

        daemon = Mock()
        daemon.methods = {"ping": lambda: "pong"}
        daemon.overlay.alive.side_effect = RuntimeError("fixture")
        with patch.object(transport, "import_module"), patch.object(transport, "log") as log:
            result = transport.dispatch(daemon, {"id": 1, "method": "ping", "params": {"agent": {"key": "fixture"}}})
        self.assertEqual(result, {"id": 1, "result": "pong"})
        log.assert_called_once()
