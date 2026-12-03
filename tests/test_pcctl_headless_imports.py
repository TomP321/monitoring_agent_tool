"""The desktop packages must import without loading PyGObject or touching the desktop."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class OptionalDesktopImports(unittest.TestCase):
    def test_imports_do_not_load_gi(self):
        script = """
import sys
import pcctl.hook, pcctl.mcp, pcctl.journal, pcctl.gateway
import pcctl.cli, pcctl.daemon, pcctl.desktop, pcctl.overlay, pcctl.perf
import pcctl.panel, pcctl.recorder, pcctl.ensure, pcctl.selftest, pcctl.testwin
assert not any(name == "gi" or name.startswith("gi.") for name in sys.modules)
"""
        with tempfile.TemporaryDirectory() as home:
            env = {k: v for k, v in os.environ.items() if not k.startswith("XDG_")}
            env.update(HOME=home, XDG_RUNTIME_DIR=home, XDG_STATE_HOME=home, XDG_CONFIG_HOME=home)
            result = subprocess.run([sys.executable, "-c", script], cwd=ROOT, env=env, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_hook_help_uses_the_launcher_hot_path(self):
        with tempfile.TemporaryDirectory() as home:
            env = {k: v for k, v in os.environ.items() if not k.startswith("XDG_")}
            env.update(HOME=home, XDG_RUNTIME_DIR=home, XDG_STATE_HOME=home, XDG_CONFIG_HOME=home)
            result = subprocess.run(
                [str(ROOT / "bin/pcctl"), "hook", "--help"], env=env, input="", capture_output=True, text=True
            )
            self.assertEqual((result.returncode, result.stderr), (0, ""))
            self.assertEqual(
                result.stdout,
                "usage: pcctl hook {session-start,prompt,pre-tool,post-tool,tool-failed,stop,notify,session-end} < JSON\n",
            )
