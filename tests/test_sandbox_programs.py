"""Pure-logic coverage for the programs installed in the sandbox image."""

import base64
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import tomllib
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "sandbox/image/lib"))

from sandboxd import accounts, limits, usage
from sandboxd.session import Config as SessionConfig, Session
from sandboxd.session.service import Availability, service_table, supervise
from sandboxd.session.services import RestartAction, restart_action
from sandboxd.session.settings import x_authority, x_display


class RecorderPruneTest(unittest.TestCase):
    def test_prune_survives_disappearing_segment(self) -> None:
        from sandboxd import recorder

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            segment = path / "segment.mp4"
            segment.touch()
            config = replace(recorder.Config.from_env(), dir=path)
            original = Path.stat
            calls = 0

            def disappearing_stat(file: Path, **kwargs: object) -> os.stat_result:
                nonlocal calls
                if file == segment:
                    calls += 1
                    if calls == 2:
                        raise FileNotFoundError(file)
                return original(file, **kwargs)

            with patch.object(Path, "stat", disappearing_stat), patch.object(Path, "is_file", return_value=True):
                recorder.prune(config)
            self.assertGreaterEqual(calls, 2)


class NumericConfigurationTest(unittest.TestCase):
    def test_malformed_numeric_environment_uses_defaults(self) -> None:
        from sandboxd.launcher.configuration import Config as LauncherConfig
        from sandboxd.monitor.configuration import Config as MonitorConfig
        from sandboxd.configuration import UsageConfig, RecorderConfig

        for config, key, field, default in (
            (LauncherConfig, "SANDBOX_WORKER_IDLE_S", "idle_s", 300),
            (LauncherConfig, "SANDBOX_WORKER_CPUS", "cpus", 0),
            (MonitorConfig, "SANDBOX_MONITOR_KEEP_GB", "keep", 50e9),
            (UsageConfig, "SANDBOX_USAGE_TOP", "top", 5),
            (RecorderConfig, "SANDBOX_WATCH_FPS", "fps", 12),
        ):
            with self.subTest(key=key), patch.dict(os.environ, {key: "abc"}, clear=True):
                with contextlib.redirect_stderr(io.StringIO()) as stderr:
                    self.assertEqual(getattr(config.from_env(), field), default)
                self.assertEqual(len(stderr.getvalue().splitlines()), 1)
                self.assertIn(key, stderr.getvalue())


class SessionTest(unittest.TestCase):
    def test_service_table_desktop_and_headless(self):
        available = Availability(True, True, True, True)
        with patch.dict(
            os.environ, {"SANDBOX_RESOLUTION": "800x600", "SANDBOX_MCP_LISTEN": "0.0.0.0:9999"}, clear=True
        ):
            config = SessionConfig.from_env()
        session = Session(replace(config, desktop=True))
        services = service_table(session, available)
        self.assertEqual(
            [s.name for s in services],
            [
                "exectrace",
                "system-bus",
                "dbus",
                "pipewire",
                "wireplumber",
                "gnome-shell",
                "pcctld",
                "recorder",
                "usage",
                "mcp",
            ],
        )
        self.assertEqual([s.name for s in services if s.vital], ["dbus"])
        shell = next(s for s in services if s.name == "gnome-shell")
        self.assertEqual(shell.argv, ["gnome-shell", "--headless", "--wayland", "--virtual-monitor", "800x600"])
        self.assertEqual(shell.ready_timeout, 120)
        self.assertEqual((shell.on_line.func, shell.on_line.args), (x_display, (session,)))
        self.assertEqual((shell.after_start.func, shell.after_start.args), (x_authority, (session,)))
        self.assertEqual(services[-1].argv, [config.pcctl, "mcp", "--http", "0.0.0.0:9999"])
        headless = Session(replace(config, desktop=False, listen=""))
        self.assertEqual(
            [s.name for s in service_table(headless, available)], ["exectrace", "system-bus", "dbus", "pcctld", "usage"]
        )
        self.assertEqual(
            [s.name for s in service_table(headless, Availability(False, False, False, False))], ["dbus", "pcctld"]
        )

    def test_restart_policy(self):
        decide = lambda alive, vital, elapsed, pause=4: restart_action(
            alive=alive, vital=vital, elapsed=elapsed, pause=pause
        )
        self.assertEqual(decide(True, False, 60), RestartAction.KEEP)
        self.assertEqual(decide(True, True, 60.001), RestartAction.RESET)
        self.assertEqual(decide(False, True, 0), RestartAction.EXIT)
        self.assertEqual(decide(False, False, 3.99), RestartAction.WAIT)
        self.assertEqual(decide(False, False, 4), RestartAction.RESTART)

    def test_vital_service_exit_status_is_returned(self) -> None:
        from unittest.mock import Mock
        from sandboxd.session.services import Service

        for status in (23, 0, -9):
            with self.subTest(status=status):
                session = Session(SessionConfig.from_env())
                vital = Service(session, "fixture", ["fixture"], vital=True)
                vital.proc = Mock(returncode=status)
                vital.proc.poll.return_value = status
                with (
                    patch.object(session.stopping, "wait", side_effect=[False, True]),
                    contextlib.redirect_stdout(io.StringIO()) as stdout,
                ):
                    self.assertEqual(supervise(session, [vital]), status)
                self.assertIn(f"status {status}", stdout.getvalue())

    def test_vital_service_startup_exit_status_is_returned(self) -> None:
        from unittest.mock import Mock
        from sandboxd.session import service
        from sandboxd.session.services import Service

        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {}, clear=True):
            config = replace(SessionConfig.from_env(), runtime=directory, log_dir=directory, desktop=False)
            session = Session(config)
            vital = Service(session, "fixture", ["fixture"], vital=True)
            vital.proc = Mock(returncode=17)
            vital.proc.poll.return_value = 17
            with (
                patch.object(service, "attach_accounts"),
                patch.object(service, "write_env_file"),
                patch.object(service, "describe_graphics"),
                patch.object(service.Availability, "detect", return_value=Availability(False, False, False, False)),
                patch.object(service, "service_table", return_value=[vital]),
                patch.object(service, "start_service", return_value=False),
                patch.object(service.signal, "signal"),
                patch.object(Path, "unlink"),
                patch.object(Path, "stat", side_effect=FileNotFoundError),
                patch.object(Path, "mkdir"),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                self.assertEqual(service.serve(session), 17)

    def test_supervision_retains_backoff_and_vital_exit(self):
        from sandboxd.session.services import Service

        session = Session(SessionConfig.from_env())
        svc = Service(session, "fixture", ["fixture"])
        svc.pause, svc.last_start = 20.0, 0.0
        with (
            patch.object(session.stopping, "wait", side_effect=[False, True]),
            patch("sandboxd.session.service.start_service", return_value=True) as start,
            patch("sandboxd.session.service.time.monotonic", return_value=20),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(supervise(session, [svc]), 0)
        start.assert_called_once_with(svc)
        self.assertEqual(svc.pause, 30.0)

        session = Session(SessionConfig.from_env())
        vital = Service(session, "dbus", ["fixture"], vital=True)
        with (
            patch.object(session.stopping, "wait", side_effect=[False, True]),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(supervise(session, [vital]), 1)
        self.assertTrue(session.stopping.is_set())


class AccountTest(unittest.TestCase):
    def apply(self, home, env, files=None):
        home.mkdir(exist_ok=True)
        notes = home / "notes"
        notes.write_text("Fixture instructions.\n")
        secrets = home / "secrets"
        secrets.mkdir(exist_ok=True)
        for name, value in (files or {}).items():
            (secrets / name).write_text(value)
        env_out = home / "accounts.env"
        with patch.dict(
            os.environ,
            {"HOME": str(home), "SANDBOX_NOTES": str(notes), "SANDBOX_ENV_OUT": str(env_out), **env},
            clear=True,
        ):
            config = replace(accounts.Config.from_env(), secrets_dir=secrets)
        with patch("sandboxd.accounts.subprocess.run", return_value=subprocess.CompletedProcess([], 0, "", "")) as run:
            with contextlib.redirect_stdout(io.StringIO()) as stdout:
                self.assertEqual(accounts.serve(config, ["apply"]), 0)
            return env_out.read_text(), stdout.getvalue(), run.call_args_list

    def test_credential_combinations_and_precedence(self):
        auth = '{"tokens": {"refresh_token": "fixture"}}'
        cases = [
            ({}, {}, "", False, False),
            ({"ANTHROPIC_API_KEY": "fixture-api-key"}, {}, "ANTHROPIC_API_KEY=fixture-api-key\n", False, False),
            (
                {"CLAUDE_CODE_OAUTH_TOKEN": "fixture-oauth", "ANTHROPIC_API_KEY": "fixture-api-key"},
                {},
                "CLAUDE_CODE_OAUTH_TOKEN=fixture-oauth\n",
                False,
                False,
            ),
            ({"OPENAI_API_KEY": "fixture-openai"}, {}, "OPENAI_API_KEY=fixture-openai\n", True, False),
            ({"CODEX_AUTH_JSON": auth, "OPENAI_API_KEY": "fixture-openai"}, {}, "", False, True),
            ({"CODEX_AUTH_JSON": base64.b64encode(auth.encode()).decode()}, {}, "", False, True),
            (
                {"ANTHROPIC_API_KEY": "env-value"},
                {"anthropic_api_key": "  file-value\n"},
                "ANTHROPIC_API_KEY=file-value\n",
                False,
                False,
            ),
            (
                {"CODEX_AUTH_JSON": "not-json", "OPENAI_API_KEY": "fixture-openai"},
                {},
                "OPENAI_API_KEY=fixture-openai\n",
                True,
                False,
            ),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            for i, (env, files, expected, login, has_auth) in enumerate(cases):
                with self.subTest(env=env.keys(), files=files.keys()):
                    home = Path(tmp) / str(i)
                    out, log, calls = self.apply(home, env, files)
                    self.assertEqual(out, expected)
                    self.assertEqual(bool(calls), login)
                    self.assertEqual((home / ".codex/auth.json").exists(), has_auth)
                    if has_auth:
                        self.assertEqual((home / ".codex/auth.json").read_text(), auth)
                    self.assertNotIn("fixture-openai", log)
                    self.assertNotIn("fixture-api-key", log)
                    self.assertEqual((home / "accounts.env").stat().st_mode & 0o777, 0o600)
                    self.assertEqual(json.loads((home / ".claude.json").read_text())["hasCompletedOnboarding"], True)
                    self.assertIn("Fixture instructions.", (home / ".codex/AGENTS.md").read_text())

    def test_models_effort_autonomous_and_renewed_auth(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            self.apply(
                home,
                {
                    "SANDBOX_AUTONOMOUS": "1",
                    "SANDBOX_CLAUDE_MODEL": "fixture-claude",
                    "SANDBOX_CODEX_MODEL": "fixture-codex",
                    "SANDBOX_CLAUDE_EFFORT": "high",
                    "SANDBOX_CODEX_EFFORT": "low",
                    "CODEX_AUTH_JSON": '{"tokens": {"refresh_token":"old"}}',
                },
            )
            settings = json.loads((home / ".claude/settings.json").read_text())
            self.assertEqual(settings["permissions"]["defaultMode"], "bypassPermissions")
            self.assertEqual((settings["model"], settings["effortLevel"]), ("fixture-claude", "high"))
            codex = tomllib.loads((home / ".codex/config.toml").read_text())
            self.assertEqual((codex["model"], codex["model_reasoning_effort"]), ("fixture-codex", "low"))
            self.assertEqual((codex["approval_policy"], codex["sandbox_mode"]), ("never", "danger-full-access"))
            renewed = '{"tokens":{"refresh_token":"new"}}'
            (home / ".codex/auth.json").write_text(renewed)
            out, _, calls = self.apply(home, {"CODEX_AUTH_JSON": '{"tokens":{"refresh_token":"old"}}'})
            self.assertEqual(out, "")
            self.assertFalse(calls)
            self.assertEqual((home / ".codex/auth.json").read_text(), renewed)
            settings = json.loads((home / ".claude/settings.json").read_text())
            self.assertNotIn("defaultMode", settings["permissions"])
            self.assertNotIn("effortLevel", settings)
            codex = tomllib.loads((home / ".codex/config.toml").read_text())
            self.assertNotIn("approval_policy", codex)
            self.assertNotIn("sandbox_mode", codex)
            self.assertNotIn("model_reasoning_effort", codex)


class UsageTest(unittest.TestCase):
    def test_memory_missing_or_malformed_meminfo(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            cg = path / "cg"
            cg.mkdir()
            config = replace(usage.Config.from_env(), proc=path, cg=cg)
            for contents in (None, b"MemTotal: broken kB\nMemAvailable: bad kB\n", b"MemTotal: \xff kB\n"):
                with self.subTest(contents=contents):
                    if contents is not None:
                        (path / "meminfo").write_bytes(contents)
                    self.assertEqual(usage.memory(config), {"mem": 0, "mem_limit": None})
                    (cg / "memory.current").write_text("123")
                    self.assertEqual(usage.memory(config), {"mem": 123, "mem_cache": 0, "mem_limit": None})
                    (cg / "memory.max").write_text("456")
                    self.assertEqual(usage.memory(config)["mem_limit"], 456)
                    (cg / "memory.current").unlink()
                    (cg / "memory.max").unlink()

    def test_cgroup_v2_and_proc_fixtures(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            cg, proc = p / "cgroup", p / "proc"
            cg.mkdir()
            proc.mkdir()
            (proc / "net").mkdir()
            fixtures = {
                cg / "cpu.max": "150000 100000\n",
                cg / "cpu.stat": "usage_usec 234567\nuser_usec 7\ninvalid\nsystem_usec nope\n",
                cg / "memory.current": "4096\n",
                cg / "memory.max": "8192\n",
                cg / "memory.stat": "inactive_file 1024\nfile 2048\n",
                cg / "io.stat": "8:0 rbytes=12 wbytes=90 rios=3\n8:1 rbytes=30 wbytes=10\n",
                proc / "meminfo": "MemTotal: 100 kB\nMemAvailable: 60 kB\n",
                proc / "net/dev": "head\nhead\nlo: 100 0 0 0 0 0 0 0 200\neth0: 12 0 0 0 0 0 0 0 30\n",
            }
            for path, value in fixtures.items():
                path.write_text(value)
            config = replace(usage.Config.from_env(), cg=cg, proc=proc, page=4096)
            sampler = config
            self.assertEqual(usage.cpus_available(sampler), 1.5)
            self.assertEqual(usage.cpu_usec(sampler), 234567)
            self.assertEqual(usage.memory(sampler), {"mem": 3072, "mem_cache": 2048, "mem_limit": 8192})
            self.assertEqual(usage.io_bytes(sampler), (42, 100))
            self.assertEqual(usage.net_bytes(sampler), (12, 30))
            (cg / "memory.max").write_text("max\n")
            self.assertEqual(usage.memory(sampler)["mem_limit"], 102400)
            (cg / "memory.current").unlink()
            self.assertEqual(usage.memory(sampler), {"mem": 40960, "mem_limit": 102400})
            (cg / "cpu.max").write_text("max 100000\n")
            with patch("sandboxd.usage.os.sched_getaffinity", return_value={1, 3, 5}):
                self.assertEqual(usage.cpus_available(sampler), 3)
            (proc / "12").mkdir()
            fields = ["0"] * 22
            fields[11], fields[12], fields[21] = "7", "11", "3"
            (proc / "12/stat").write_text("12 (one ) name) " + " ".join(fields))
            (proc / "12/cmdline").write_text("test\0--flag\0")
            self.assertEqual(usage.processes(sampler), {12: ("one ) name", 18, 12288)})
            self.assertEqual(usage.cmdline(sampler, 12), "test --flag")


class LimitsTest(unittest.TestCase):
    def test_normalize_aliases_and_status_line(self):
        rate = {
            "five_hour": {"utilization": 0.27, "resetsAt": "1970-01-01T00:01:00Z"},
            "seven_day": {"used_percentage": 33, "resets_at": "not-a-date"},
        }
        expected = {
            "five_hour": {"used_pct": 27.0, "resets_at": 60.0, "window_min": 300},
            "seven_day": {"used_pct": 33.0, "resets_at": None, "window_min": 10080},
        }
        self.assertEqual(limits.normalize(rate), expected)
        self.assertEqual(limits.normalize({"five_hour": {"used": "not a number"}, "seven_day": []}), {})
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "logs/limits.jsonl"
            with (
                patch(
                    "sys.stdin", io.StringIO(json.dumps({"model": {"display_name": "Fixture"}, "rate_limits": rate}))
                ),
                patch("sandboxd.limits.time.time", return_value=120),
                contextlib.redirect_stdout(io.StringIO()) as stdout,
            ):
                limits.statusline(limits.Config(path))
            self.assertEqual(stdout.getvalue(), "Fixture · 5h 27% · week 33%\n")
            self.assertEqual(
                json.loads(path.read_text()), {"t": 120, "agent": "claude", "source": "statusline", **expected}
            )


class RecorderTest(unittest.TestCase):
    def test_prune_keeps_the_newest_segment_even_over_budget(self):
        from sandboxd import recorder

        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for i in range(3):
                segment = folder / f"watch-{i}.mp4"
                segment.write_bytes(b"1234")
                os.utime(segment, (100 + i, 100 + i))
            r = replace(recorder.Config.from_env(), dir=folder, keep=5)
            recorder.prune(r)
            self.assertEqual([p.name for p in folder.iterdir()], ["watch-2.mp4"])
            recorder.prune(replace(r, keep=0))
            self.assertEqual([p.name for p in folder.iterdir()], ["watch-2.mp4"])


class ExecTraceTest(unittest.TestCase):
    def test_datagram_shape_redaction_and_length(self):
        from sandboxd.exectrace import parse_datagram, ARG_LIMIT

        def redact(text):
            return text.replace("fixture-secret", "<redacted>")

        self.assertIsNone(parse_datagram(b"bad", 1, redact))
        self.assertIsNone(parse_datagram(b"1 2 3\n/\ncommand", 1, redact))
        with patch("sandboxd.exectrace.time.time", return_value=100.1234):
            record = parse_datagram(b"7 2 1000\n/work\ncommand\0fixture-secret\0", 1, redact)
            long = parse_datagram(b"7 2 1000\n/\n" + b"x" * (ARG_LIMIT + 2), 1, redact)
        self.assertEqual(
            record, {"t": 100.123, "pid": 7, "ppid": 2, "uid": 1000, "cwd": "/work", "cmd": "command <redacted>"}
        )
        self.assertEqual(long["cmd"], "x" * ARG_LIMIT)
        self.assertEqual(long["chars"], ARG_LIMIT + 2)

    def test_rotation_keeps_three_previous_files(self):
        from sandboxd.exectrace import Config, rotate

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "exec.jsonl"
            for suffix, content in (("", "new"), (".1", "older"), (".2", "old"), (".3", "oldest")):
                Path(str(out) + suffix).write_text(content)
            rotate(Config(str(Path(tmp) / "exec.sock"), out))
            self.assertFalse(out.exists())
            self.assertEqual([Path(str(out) + f".{i}").read_text() for i in (1, 2, 3)], ["new", "older", "old"])
