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
home = os.environ["HOME"]
paths = [ensure.CLAUDE_JSON, ensure.CLAUDE_SETTINGS, ensure.CLAUDE_MD, ensure.CODEX_TOML, ensure.CODEX_HOOKS,
         ensure.CODEX_MD, ensure.SYSTEMD_DIR, ensure.EXT_DIR, ensure.LAUNCHER]
assert all(p.startswith(home + os.sep) for p in paths), "not isolated"

def dump(path, doc):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(doc if isinstance(doc, str) else json.dumps(doc))

mine = {"type": "command", "command": "/usr/bin/my-own-hook"}
settings = {"permissions": {"allow": ["Bash(ls:*)", "mcp__pc"], "deny": ["Read(./secret)"]},
            "hooks": {"Stop": [{"hooks": [mine]}]}, "model": "opus"}
ensure._merge_hooks(settings, ensure.CLAUDE_EVENTS)
dump(ensure.CLAUDE_SETTINGS, settings)
dump(ensure.CLAUDE_JSON, {"mcpServers": {"pc": ensure.MCP_ENTRY, "other": {"command": "x"}}, "userID": "u"})
dump(ensure.CLAUDE_MD, "# My notes\n\nkeep this\n\n" + ensure.NOTE + "\n")
dump(ensure.CODEX_TOML, 'model = "gpt"\n\n' + ensure._toml_block() + '\n[mcp_servers.other]\ncommand = "x"\n')
hooks = {"hooks": {"Stop": [{"hooks": [mine]}]}}
ensure._merge_hooks(hooks, ensure.CODEX_EVENTS)
dump(ensure.CODEX_HOOKS, hooks)
dump(ensure.CODEX_MD, ensure.NOTE + "\n")
dump(ensure.LAUNCHER, "[Desktop Entry]\n")
os.makedirs(os.path.dirname(ensure.EXT_DIR), exist_ok=True)
os.symlink(sys.argv[1], ensure.EXT_DIR)
link = os.path.join(home, ".local", "bin", "pcctl")
os.makedirs(os.path.dirname(link))
os.symlink(ensure.BIN, link)

dry = ensure.uninstall(ensure.Report(check=True))
assert dry.changed and os.path.exists(ensure.LAUNCHER) and "pcctl" in open(ensure.CLAUDE_MD).read(), "--check changed something"
rep = ensure.uninstall(ensure.Report())
again = ensure.uninstall(ensure.Report())
print(json.dumps({
    "problems": rep.problems, "second_run": again.changed,
    "settings": json.load(open(ensure.CLAUDE_SETTINGS)), "claude_json": json.load(open(ensure.CLAUDE_JSON)),
    "claude_md": open(ensure.CLAUDE_MD).read(), "toml": open(ensure.CODEX_TOML).read(),
    "codex_hooks": json.load(open(ensure.CODEX_HOOKS)), "codex_md": open(ensure.CODEX_MD).read(),
    "left": [p for p in (ensure.LAUNCHER, ensure.EXT_DIR, link) if os.path.lexists(p)]}))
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
