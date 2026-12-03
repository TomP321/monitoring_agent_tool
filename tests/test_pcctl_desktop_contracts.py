"""Headless byte-level desktop contracts captured before stage 3B."""

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from pcctl import cli, panel, perf
from tests.test_perf import FakeSensors

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = Path(__file__).with_name("golden") / "pcctl_desktop.json"
NOW = 1700000000.0


def help_output():
    parser = cli.build_parser()
    commands = next(action.choices for action in parser._actions if action.dest == "cmd")
    result = {}
    for args in [[], ["--help"], ["--version"], *[[name, "--help"] for name in commands]]:
        output, errors = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
            try:
                status = cli.main(args)
            except SystemExit as exit_error:
                status = exit_error.code
        result[" ".join(args)] = [status, output.getvalue(), errors.getvalue()]
    return result


def parser_structure():
    """Every command's arguments as data: the contract argparse renders differently on each Python."""

    def describe(parser):
        actions = []
        for action in parser._actions:
            if action.dest == "cmd":
                continue
            actions.append(
                {
                    "options": list(action.option_strings),
                    "dest": action.dest,
                    "kind": type(action).__name__,
                    "nargs": action.nargs,
                    "const": repr(action.const),
                    "default": repr(action.default),
                    "type": getattr(action.type, "__name__", repr(action.type)),
                    "choices": list(action.choices) if action.choices is not None else None,
                    "required": action.required if action.option_strings else None,
                    "help": action.help,
                    "metavar": action.metavar,
                    "version": getattr(action, "version", None),
                }
            )
        return {"prog": parser.prog, "description": parser.description, "epilog": parser.epilog, "actions": actions}

    parser = cli.build_parser()
    commands = next(action.choices for action in parser._actions if action.dest == "cmd")
    return {"": describe(parser), **{name: describe(sub) for name, sub in commands.items()}}


def telemetry():
    sensors = FakeSensors()
    sampler = perf.PerfSampler(reader=sensors, clock=sensors.clock)
    sampler.sample_now()
    first = sampler.changes("fixture", force=True)
    sensors.now = 20
    sensors.cpu, sensors.ram, sensors.gpu_util, sensors.vram, sensors.cpu_temp = 95, 9500, 90, 3900, 92
    sampler.sample_now()
    changes = sampler.changes("fixture")
    snapshot = sampler.snapshot()
    return {
        "snapshot": snapshot,
        "text": perf.format_snapshot(snapshot),
        "initial": perf.format_changes(first),
        "changes": changes,
        "change_text": perf.format_changes(changes),
        "history": sampler.history(),
        "events": sampler.events(),
        "thresholds": dict(perf.DEFAULT_THRESHOLDS),
        "meters": [asdict(meter) for meter in panel.hardware_meters(snapshot)],
    }


def panel_logic():
    agents = [
        {"kind": "codex", "key": "codex:42", "pid": 42, "state": "working", "seen": NOW - 400},
        {"kind": "claude", "key": "claude:21", "pid": 21, "state": "waiting", "seen": NOW},
        {"kind": "other", "key": "other:15", "alive": False, "state": "idle"},
    ]
    row = panel.activity_row(
        {
            "t": NOW,
            "op": "shell",
            "agent": "codex",
            "key": "codex:42",
            "d": {"cmd": "printf hello"},
            "ms": 12,
            "focus": {"app": "Terminal", "title": "Fixture"},
        }
    )
    previous = {}
    panel.transitions(previous, agents, NOW)
    transitions = panel.transitions(previous, [dict(agents[0], state="idle")], NOW + 90)
    return {
        "agents": [
            [panel.agent_title(a), panel.agent_state(a), panel.silence(a, NOW)] for a in panel.ordered_agents(agents)
        ],
        "row": asdict(row),
        "matches": [panel.matches(row, chip=chip) for chip in panel.CHIPS],
        "transitions": transitions,
        "elapsed": [panel.elapsed(n) for n in (None, 0, 61, 3601)],
        "age": [panel.age(n) for n in (None, 0, 61, 3601, 86400)],
    }


def overlay_logic():
    from pcctl import overlay
    from tests.test_overlay import FakeShell

    shell = FakeShell(version=4)
    monitors = [SimpleNamespace(index=0, x=0, y=0), SimpleNamespace(index=1, x=1920, y=-100)]
    state = overlay.Overlay(
        {"overlay_colors": {"codex": "#123456"}}, shell, lambda msg: None, layout=lambda: monitors, default=lambda: 1
    )
    result = []
    glib = SimpleNamespace(Error=RuntimeError, Variant=lambda signature, values: SimpleNamespace(unpack=lambda: values))
    gio = SimpleNamespace(DBusCallFlags=SimpleNamespace(NONE=0))
    with (
        patch.object(overlay.time, "monotonic", return_value=1000) as clock,
        patch(
            "pcctl.overlay.operations.import_module", side_effect=lambda name: glib if name.endswith("GLib") else gio
        ),
    ):
        state.note("screenshot", {"kind": "codex", "key": "codex:42"}, {})
        result.append(state.status())
        clock.return_value += 3
        state.note("actions", {"kind": "claude", "key": "claude:21"}, {}, [0])
        result.append(state.status())
        clock.return_value += 46
        state.tick()
        result.append(state.status())
        state.manual("other", 5, [1])
        result.append(state.status())
    return {"status": result, "calls": shell.bus.calls}


def desktop_layout():
    from pcctl.desktop import Desktop, DesktopError, Monitor, Session

    desktop = Desktop.__new__(Desktop)
    desktop.cfg = {"default_monitor": 1}
    monitors = [
        Monitor(0, "DP-1", "Primary", 0, 0, 1920, 1080, 1.0, True),
        Monitor(1, "HDMI-1", "Side", -1280, 20, 1280, 720, 1.5, False),
    ]
    desktop.ensure_open = lambda: Session("fixture", monitors, [], 1)
    results = {"monitors": [m.info() for m in monitors]}
    results["choices"] = [desktop.choose(monitors, selector).index for selector in (None, 0, "hdmi-1", "Side")]
    results["coordinates"] = [
        [mon.index, x, y]
        for mon, x, y in (desktop.monitor_at(*point) for point in ((-100, 50), (100, 100), (-1400, 0)))
    ]
    results["errors"] = []
    for selector in (5, "missing"):
        try:
            desktop.choose(monitors, selector)
        except DesktopError as e:
            results["errors"].append(str(e))
    return results


def recording_paths():
    from pcctl import recorder
    from tests.test_recorder import Launched

    with tempfile.TemporaryDirectory() as folder:
        with (
            patch.object(recorder.time, "time", return_value=NOW),
            patch.object(recorder.time, "monotonic", return_value=1000),
            patch.object(recorder.time, "strftime", return_value="20231114-221320"),
        ):
            state = Launched({"record_dir": folder})
            first = state.start()
            original = Path(first["path"])
            original.write_bytes(b"fixture")
            state.finish(state.find(), "time limit")
            second = state.start()
            result = {"first": first, "second": second, "status": state.status()}
    return json.loads(json.dumps(result).replace(folder, "<videos>"))


def fake_daemon(daemon):
    from pcctl.configuration_values import defaults
    from pcctl.desktop import Monitor

    state = daemon.Daemon.__new__(daemon.Daemon)
    state.cfg = defaults()
    state.started = NOW - 12
    state.desktop = Mock()
    monitor = Monitor(1, "Fixture-1", "Fixture", 0, 0, 1920, 1080, 1.0, True)
    state.desktop.monitor.return_value = monitor
    state.desktop.monitors.return_value = [monitor.info()]
    state.desktop.is_open.return_value = True
    state.desktop.screenshot.return_value = {"data": b"fixture", "width": 2, "height": 1}
    state.desktop.type_text.return_value = {"pasted": 0}
    state.desktop.clipboard_get.return_value = {"text": "fixture"}
    state.desktop.clipboard_set.return_value = 7
    state.shell = Mock()
    state.shell.state.return_value = {"pointer": [1, 2], "overview": False, "locked": False}
    state.shell.available.return_value = True
    state.shell.windows.return_value = []
    state.keymap = Mock()
    state.keymap.current_group.return_value = 0
    state.overlay = Mock()
    state.overlay.status.return_value = {"enabled": True}
    state.recorder = Mock()
    state.recorder.status.return_value = {"active": [], "finished": [], "directory": "/fixture/videos"}
    state.tracker = Mock()
    state.tracker.snapshot.return_value = {"agents": []}
    state.perf, state.perf_alert_t = None, {}
    state.perf_import_error = None
    state.journal = SimpleNamespace(enabled=True, text=True, path="/fixture/activity.jsonl", failing=False)
    state.ctx = SimpleNamespace()
    state.req_n = iter(range(100))
    state.record = Mock()
    state.methods = {name[4:]: getattr(state, name) for name in dir(state) if name.startswith("rpc_")}
    return state


def daemon_requests():
    from pcctl import daemon

    state = fake_daemon(daemon)
    cases = [
        ("ping", {}),
        ("status", {}),
        ("agents", {}),
        ("hook", {"event": "pre-tool"}),
        ("monitors", {}),
        ("session", {}),
        ("session", {"action": "wrong"}),
        ("shutdown", {}),
        ("overlay", {}),
        ("overlay", {"action": "wrong"}),
        ("screenshot", {}),
        ("record", {}),
        ("record", {"action": "wrong"}),
        ("actions", {"steps": [{"op": "click", "x": 10, "y": 20}, {"op": "type", "text": "fixture"}]}),
        ("actions", {"steps": []}),
        ("actions", {"steps": [{"op": "wrong"}]}),
        ("clipboard_get", {}),
        ("clipboard_set", {"text": "fixture"}),
        ("windows", {}),
        ("windows", {"action": "state"}),
        ("perf", {}),
        ("missing", {}),
        ("session", {"unexpected": True}),
    ]
    with (
        patch.object(daemon.time, "time", return_value=NOW),
        patch.object(daemon.os, "getpid", return_value=42),
        patch("pcctl.daemon.transport.import_module", return_value=SimpleNamespace(Error=RuntimeError)),
        patch("pcctl.daemon.status.import_module", return_value=SimpleNamespace(idle_add=Mock())),
    ):
        return [
            state.handle({"id": i, "method": method, "params": params}) for i, (method, params) in enumerate(cases)
        ] + [state.handle([])]


ENSURE_SCRIPT = """
import contextlib, io, json, os, stat
from pathlib import Path
from unittest.mock import patch
from pcctl import ensure
home = Path(os.environ["HOME"])
def files():
    result = {}
    for path in sorted(home.rglob("*")):
        if path.is_symlink():
            result[str(path.relative_to(home))] = {"link": str(path.readlink())}
        elif path.is_file() and not path.is_relative_to(home / "fake-bin"):
            result[str(path.relative_to(home))] = {"bytes": path.read_text(), "mode": stat.S_IMODE(path.stat().st_mode)}
    return result
results = {}
with patch.object(ensure.time, "time", return_value=1700000000.0):
    for name, command in (("check", lambda: ensure.main(check=True)), ("install", ensure.main),
                          ("again", ensure.main), ("uninstall", ensure.uninstall_main)):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            status = command()
        results[name] = {"stdout": output.getvalue(), "status": status, "files": files()}
print(json.dumps(results))
"""


def ensure_writes():
    with tempfile.TemporaryDirectory() as folder:
        home = Path(folder)
        fake = home / "fake-bin"
        fake.mkdir()
        for name, contents in {
            "claude": "exit 1",
            "codex": "exit 0",
            "systemctl": "exit 0",
            "gnome-shell": "exit 0",
            "gnome-extensions": "exit 0",
            "gsettings": 'echo "[]"',
            "gdbus": "exit 1",
        }.items():
            path = fake / name
            path.write_text("#!/bin/sh\n" + contents + "\n")
            path.chmod(0o755)
        (home / ".claude").mkdir()
        (home / ".claude/settings.json").write_text('{"model":"fixture","permissions":{"allow":["Bash(ls:*)"]}}\n')
        (home / ".claude.json").write_text('{"mcpServers":{"other":{"command":"fixture"}}}\n')
        (home / ".codex").mkdir()
        (home / ".codex/config.toml").write_text('model = "fixture"\n[mcp_servers.other]\ncommand = "fixture"\n')
        for path in (home / ".claude/settings.json", home / ".claude.json", home / ".codex/config.toml"):
            path.chmod(0o664)
        env = {"HOME": folder, "PATH": str(fake), "PYTHONPATH": str(ROOT), "TZ": "UTC"}
        proc = subprocess.run(
            [sys.executable, "-c", ENSURE_SCRIPT], env=env, capture_output=True, text=True, check=True, umask=0o002
        )
        return json.loads(proc.stdout.replace(folder, "<home>").replace(str(ROOT), "<checkout>"))


def capture():
    try:
        with patch.dict(os.environ, {"TZ": "UTC", "COLUMNS": "80", "NO_COLOR": "1", "PYTHON_COLORS": "0"}):
            time.tzset()
            return {
                "help": help_output(),
                "parser": parser_structure(),
                "perf": telemetry(),
                "panel": panel_logic(),
                "overlay": overlay_logic(),
                "daemon": daemon_requests(),
                "recordings": recording_paths(),
                "desktop_layout": desktop_layout(),
                "ensure": ensure_writes(),
            }
    finally:
        time.tzset()


class DesktopContracts(unittest.TestCase):
    def test_legacy_desktop_contracts(self):
        expected = json.loads(GOLDEN.read_text())
        actual = capture()
        # the help text was captured on Python 3.14; argparse formats it differently elsewhere, the parser is the same
        if sys.version_info[:2] != (3, 14):
            expected.pop("help")
            actual.pop("help")
        self.assertEqual(
            json.dumps(actual, ensure_ascii=False, indent=2) + "\n",
            json.dumps(expected, ensure_ascii=False, indent=2) + "\n",
        )
