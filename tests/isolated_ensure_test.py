"""Exercise the registration logic against an isolated HOME: fresh install, wiped entries, foreign content,
corrupted files. The real ~/.claude and ~/.codex are never touched."""

import json, os, sys, tomllib

fake = sys.argv[1]
os.environ["HOME"] = fake
os.environ["CODEX_HOME"] = os.path.join(fake, ".codex")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from pcctl.ensure.configuration import load
from pcctl.ensure.report import Report
from pcctl.ensure.templates import HOOKS, codex_entry
from pcctl.ensure.codex import ensure_codex
from pcctl.ensure.claude import ensure_claude

settings_paths = load()
from pcctl import configuration as config

assert str(settings_paths.claude_settings).startswith(fake) and str(settings_paths.codex_toml).startswith(fake), (
    "not isolated"
)
R = lambda: Report()


def claude_ok():
    d = json.load(open(str(settings_paths.claude_json)))
    s = json.load(open(str(settings_paths.claude_settings)))
    return (
        d["mcpServers"]["pc"]["command"] == config.BIN
        and "mcp__pc" in s["permissions"]["allow"]
        and all(any("pcctl" in h["command"] for g in s["hooks"][e] for h in g["hooks"]) for e in HOOKS)
        and "pcctl:begin" in open(str(settings_paths.claude_md)).read()
    )


def codex_ok():
    c = tomllib.load(open(str(settings_paths.codex_toml), "rb"))
    h = json.load(open(str(settings_paths.codex_hooks)))
    return (
        c["mcp_servers"]["pc"] == codex_entry(settings_paths)
        and len(h["hooks"]) >= 3
        and "pcctl:begin" in open(str(settings_paths.codex_md)).read()
    )


def step(name, ok):
    print(("PASS " if ok else "FAIL ") + name)
    return ok


res = []
# 1. brand-new install: nothing exists
r = R()
ensure_claude(settings_paths, r)
ensure_codex(settings_paths, r)
res.append(step("fresh install registers everything", claude_ok() and codex_ok() and not r.problems))
print("   ", r.problems or "")
# 2. idempotent: second run changes nothing
before = {
    p: open(p).read()
    for p in (
        str(settings_paths.claude_json),
        str(settings_paths.claude_settings),
        str(settings_paths.codex_toml),
        str(settings_paths.codex_hooks),
        str(settings_paths.claude_md),
        str(settings_paths.codex_md),
    )
}
r = R()
ensure_claude(settings_paths, r)
ensure_codex(settings_paths, r)
res.append(step("second run is a no-op", not r.changed and before == {p: open(p).read() for p in before}))
# 3. user content is preserved, wiped entries come back
s = json.load(open(str(settings_paths.claude_settings)))
s.pop("hooks")
s["permissions"] = {"allow": ["Bash(ls:*)"], "deny": ["Read(./secret)"]}
s["hooks"] = {"PostToolUse": [{"matcher": "Edit", "hooks": [{"type": "command", "command": "echo mine"}]}]}
s["theme"] = "dark"
json.dump(s, open(str(settings_paths.claude_settings), "w"))
open(str(settings_paths.codex_toml), "w").write(
    'model = "gpt-6.2-sol"\n[tui]\nsidebar_width_percent = 22\n\n[mcp_servers.other]\ncommand = "x"\n\n[mcp_servers.pc]\ncommand = "/old/path"\nargs = ["mcp"]\n[mcp_servers.pc.env]\nA = "1"\n\n[projects."/home/x"]\ntrust_level = "trusted"\n'
)
json.dump(
    {"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "echo bye"}]}]}},
    open(str(settings_paths.codex_hooks), "w"),
)
open(str(settings_paths.codex_md), "w").write("# My rules\nBe brief.\n")
d = json.load(open(str(settings_paths.claude_json)))
d.pop("mcpServers")
d["numStartups"] = 7
json.dump(d, open(str(settings_paths.claude_json), "w"))
r = R()
ensure_claude(settings_paths, r)
ensure_codex(settings_paths, r)
s = json.load(open(str(settings_paths.claude_settings)))
c = tomllib.load(open(str(settings_paths.codex_toml), "rb"))
h = json.load(open(str(settings_paths.codex_hooks)))
kept = (
    s["theme"] == "dark"
    and "Bash(ls:*)" in s["permissions"]["allow"]
    and s["permissions"]["deny"] == ["Read(./secret)"]
    and any(g.get("matcher") == "Edit" for g in s["hooks"]["PostToolUse"])
    and c["model"] == "gpt-6.2-sol"
    and c["tui"]["sidebar_width_percent"] == 22
    and c["mcp_servers"]["other"] == {"command": "x"}
    and c["projects"]["/home/x"]["trust_level"] == "trusted"
    and "env" not in c["mcp_servers"]["pc"]
    and "Stop" in h["hooks"]
    and open(str(settings_paths.codex_md)).read().startswith("# My rules\nBe brief.\n")
    and json.load(open(str(settings_paths.claude_json)))["numStartups"] == 7
)
res.append(
    step(
        "wiped entries restored, user content preserved, stale pc entry replaced",
        kept and claude_ok() and codex_ok() and not r.problems,
    )
)
print("   ", r.problems or "")
r = R()
ensure_claude(settings_paths, r)
ensure_codex(settings_paths, r)
res.append(step("stable afterwards", not r.changed))
# 4. explicit user deny is respected
s = json.load(open(str(settings_paths.claude_settings)))
s["permissions"]["allow"].remove("mcp__pc")
s["permissions"]["ask"] = ["mcp__pc__type"]
json.dump(s, open(str(settings_paths.claude_settings), "w"))
r = R()
ensure_claude(settings_paths, r)
res.append(
    step(
        "explicit ask/deny rule for pc tools is respected",
        "mcp__pc" not in json.load(open(str(settings_paths.claude_settings)))["permissions"]["allow"],
    )
)
# 5. corrupted files are left alone, not clobbered
open(str(settings_paths.claude_settings), "w").write("{ broken")
open(str(settings_paths.codex_toml), "w").write("model = \n[[[")
r = R()
ensure_claude(settings_paths, r)
ensure_codex(settings_paths, r)
res.append(
    step(
        "corrupted configs are reported and left untouched",
        open(str(settings_paths.claude_settings)).read() == "{ broken"
        and open(str(settings_paths.codex_toml)).read() == "model = \n[[["
        and len(r.problems) == 2,
    )
)
print(f"{sum(res)}/{len(res)} passed")
sys.exit(0 if all(res) else 1)
