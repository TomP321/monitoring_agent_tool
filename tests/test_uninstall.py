"""pcctl uninstall: takes out what ensure registered and leaves everything else, in a throw-away HOME."""

import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

SCRIPT = r"""
import json, os, sys
sys.path.insert(0, sys.argv[1])
from pcctl import ensure
from pcctl.ensure.configuration import load
from pcctl.ensure.report import Report
from pcctl.ensure.hooks import merge_hooks
from pcctl.ensure.templates import CLAUDE_EVENTS, CODEX_EVENTS, HOOKS, NOTE, mcp_entry, codex_entry
from pcctl.ensure.codex import toml_block, ensure_codex
from pcctl.ensure.claude import ensure_claude
from pcctl.ensure.uninstall import uninstall
settings_paths = load()
home = os.environ["HOME"]
paths = [str(settings_paths.claude_json), str(settings_paths.claude_settings), str(settings_paths.claude_md), str(settings_paths.codex_toml), str(settings_paths.codex_hooks),
         str(settings_paths.codex_md), str(settings_paths.systemd_dir), str(settings_paths.ext_dir), str(settings_paths.launcher)]
assert all(p.startswith(home + os.sep) for p in paths), "not isolated"

def dump(path, doc):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(doc if isinstance(doc, str) else json.dumps(doc))

mine = {"type": "command", "command": "/usr/bin/my-own-hook"}
settings = {"permissions": {"allow": ["Bash(ls:*)", "mcp__pc"], "deny": ["Read(./secret)"]},
            "hooks": {"Stop": [{"hooks": [mine]}]}, "model": "opus"}
merge_hooks(settings_paths, settings, CLAUDE_EVENTS)
dump(str(settings_paths.claude_settings), settings)
dump(str(settings_paths.claude_json), {"mcpServers": {"pc": mcp_entry(settings_paths), "other": {"command": "x"}}, "userID": "u"})
dump(str(settings_paths.claude_md), "# My notes\n\nkeep this\n\n" + NOTE + "\n")
dump(str(settings_paths.codex_toml), 'model = "gpt"\n\n' + toml_block(settings_paths) + '\n[mcp_servers.other]\ncommand = "x"\n')
hooks = {"hooks": {"Stop": [{"hooks": [mine]}]}}
merge_hooks(settings_paths, hooks, CODEX_EVENTS)
dump(str(settings_paths.codex_hooks), hooks)
dump(str(settings_paths.codex_md), NOTE + "\n")
dump(str(settings_paths.launcher), "[Desktop Entry]\n")
os.makedirs(os.path.dirname(str(settings_paths.ext_dir)), exist_ok=True)
os.symlink(sys.argv[1], str(settings_paths.ext_dir))
link = os.path.join(home, ".local", "bin", "pcctl")
os.makedirs(os.path.dirname(link))
os.symlink(str(settings_paths.base.bin), link)

dry = uninstall(settings_paths, Report(check=True))
assert dry.changed and os.path.exists(str(settings_paths.launcher)) and "pcctl" in open(str(settings_paths.claude_md)).read(), "--check changed something"
rep = uninstall(settings_paths, Report())
again = uninstall(settings_paths, Report())
print(json.dumps({
    "problems": rep.problems, "second_run": again.changed,
    "settings": json.load(open(str(settings_paths.claude_settings))), "claude_json": json.load(open(str(settings_paths.claude_json))),
    "claude_md": open(str(settings_paths.claude_md)).read(), "toml": open(str(settings_paths.codex_toml)).read(),
    "codex_hooks": json.load(open(str(settings_paths.codex_hooks))), "codex_md": open(str(settings_paths.codex_md)).read(),
    "left": [p for p in (str(settings_paths.launcher), str(settings_paths.ext_dir), link) if os.path.lexists(p)]}))
"""


class TestUninstall(unittest.TestCase):
    def test_only_what_ensure_registered_goes(self):
        with tempfile.TemporaryDirectory() as home:
            env = {k: v for k, v in os.environ.items() if not k.startswith("XDG_") and k != "CODEX_HOME"}
            env["HOME"] = home
            r = subprocess.run([sys.executable, "-c", SCRIPT, ROOT], env=env, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr[-800:])
            got = json.loads(r.stdout.strip().splitlines()[-1])
        mine = {"type": "command", "command": "/usr/bin/my-own-hook"}
        self.assertEqual(got["problems"], [])
        self.assertEqual(got["second_run"], [])  # nothing left to remove
        self.assertEqual(
            got["settings"],
            {
                "permissions": {"allow": ["Bash(ls:*)"], "deny": ["Read(./secret)"]},
                "hooks": {"Stop": [{"hooks": [mine]}]},
                "model": "opus",
            },
        )
        self.assertEqual(got["claude_json"], {"mcpServers": {"other": {"command": "x"}}, "userID": "u"})
        self.assertEqual(got["claude_md"].strip(), "# My notes\n\nkeep this")
        self.assertNotIn("pcctl", got["toml"])
        self.assertIn('model = "gpt"', got["toml"])
        self.assertIn("[mcp_servers.other]", got["toml"])
        self.assertEqual(got["codex_hooks"], {"hooks": {"Stop": [{"hooks": [mine]}]}})
        self.assertEqual(got["codex_md"].strip(), "")
        self.assertEqual(got["left"], [])


if __name__ == "__main__":
    unittest.main()
