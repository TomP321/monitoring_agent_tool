"""Exercise the registration logic against an isolated HOME: fresh install, wiped entries, foreign content,
corrupted files. The real ~/.claude and ~/.codex are never touched."""

import json, os, sys, tomllib

fake = sys.argv[1]
os.environ["HOME"] = fake
os.environ["CODEX_HOME"] = os.path.join(fake, ".codex")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from pcctl import ensure
from pcctl import configuration as config

assert ensure.CLAUDE_SETTINGS.startswith(fake) and ensure.CODEX_TOML.startswith(fake), "not isolated"
R = lambda: ensure.Report()


def claude_ok():
    d = json.load(open(ensure.CLAUDE_JSON))
    s = json.load(open(ensure.CLAUDE_SETTINGS))
    return (
        d["mcpServers"]["pc"]["command"] == config.BIN
        and "mcp__pc" in s["permissions"]["allow"]
        and all(any("pcctl" in h["command"] for g in s["hooks"][e] for h in g["hooks"]) for e in ensure.HOOKS)
        and "pcctl:begin" in open(ensure.CLAUDE_MD).read()
    )


def codex_ok():
    c = tomllib.load(open(ensure.CODEX_TOML, "rb"))
    h = json.load(open(ensure.CODEX_HOOKS))
    return (
        c["mcp_servers"]["pc"] == ensure.CODEX_ENTRY
        and len(h["hooks"]) >= 3
        and "pcctl:begin" in open(ensure.CODEX_MD).read()
    )


def step(name, ok):
    print(("PASS " if ok else "FAIL ") + name)
    return ok


res = []
# 1. brand-new install: nothing exists
r = R()
ensure.ensure_claude(r)
ensure.ensure_codex(r)
res.append(step("fresh install registers everything", claude_ok() and codex_ok() and not r.problems))
print("   ", r.problems or "")
# 2. idempotent: second run changes nothing
before = {
    p: open(p).read()
    for p in (
        ensure.CLAUDE_JSON,
        ensure.CLAUDE_SETTINGS,
        ensure.CODEX_TOML,
        ensure.CODEX_HOOKS,
        ensure.CLAUDE_MD,
        ensure.CODEX_MD,
    )
}
r = R()
ensure.ensure_claude(r)
ensure.ensure_codex(r)
res.append(step("second run is a no-op", not r.changed and before == {p: open(p).read() for p in before}))
# 3. user content is preserved, wiped entries come back
s = json.load(open(ensure.CLAUDE_SETTINGS))
s.pop("hooks")
s["permissions"] = {"allow": ["Bash(ls:*)"], "deny": ["Read(./secret)"]}
s["hooks"] = {"PostToolUse": [{"matcher": "Edit", "hooks": [{"type": "command", "command": "echo mine"}]}]}
s["theme"] = "dark"
json.dump(s, open(ensure.CLAUDE_SETTINGS, "w"))
open(ensure.CODEX_TOML, "w").write(
    'model = "gpt-6.2-sol"\n[tui]\nsidebar_width_percent = 22\n\n[mcp_servers.other]\ncommand = "x"\n\n[mcp_servers.pc]\ncommand = "/old/path"\nargs = ["mcp"]\n[mcp_servers.pc.env]\nA = "1"\n\n[projects."/home/x"]\ntrust_level = "trusted"\n'
)
json.dump({"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "echo bye"}]}]}}, open(ensure.CODEX_HOOKS, "w"))
open(ensure.CODEX_MD, "w").write("# My rules\nBe brief.\n")
d = json.load(open(ensure.CLAUDE_JSON))
d.pop("mcpServers")
d["numStartups"] = 7
json.dump(d, open(ensure.CLAUDE_JSON, "w"))
r = R()
ensure.ensure_claude(r)
ensure.ensure_codex(r)
s = json.load(open(ensure.CLAUDE_SETTINGS))
c = tomllib.load(open(ensure.CODEX_TOML, "rb"))
h = json.load(open(ensure.CODEX_HOOKS))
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
    and open(ensure.CODEX_MD).read().startswith("# My rules\nBe brief.\n")
    and json.load(open(ensure.CLAUDE_JSON))["numStartups"] == 7
)
res.append(
    step(
        "wiped entries restored, user content preserved, stale pc entry replaced",
        kept and claude_ok() and codex_ok() and not r.problems,
    )
)
print("   ", r.problems or "")
r = R()
ensure.ensure_claude(r)
ensure.ensure_codex(r)
res.append(step("stable afterwards", not r.changed))
# 4. explicit user deny is respected
s = json.load(open(ensure.CLAUDE_SETTINGS))
s["permissions"]["allow"].remove("mcp__pc")
s["permissions"]["ask"] = ["mcp__pc__type"]
json.dump(s, open(ensure.CLAUDE_SETTINGS, "w"))
r = R()
ensure.ensure_claude(r)
res.append(
    step(
        "explicit ask/deny rule for pc tools is respected",
        "mcp__pc" not in json.load(open(ensure.CLAUDE_SETTINGS))["permissions"]["allow"],
    )
)
# 5. corrupted files are left alone, not clobbered
open(ensure.CLAUDE_SETTINGS, "w").write("{ broken")
open(ensure.CODEX_TOML, "w").write("model = \n[[[")
r = R()
ensure.ensure_claude(r)
ensure.ensure_codex(r)
res.append(
    step(
        "corrupted configs are reported and left untouched",
        open(ensure.CLAUDE_SETTINGS).read() == "{ broken"
        and open(ensure.CODEX_TOML).read() == "model = \n[[["
        and len(r.problems) == 2,
    )
)
print(f"{sum(res)}/{len(res)} passed")
sys.exit(0 if all(res) else 1)
