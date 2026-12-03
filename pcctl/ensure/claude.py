"""Claude Code configuration merge."""

import json
from pathlib import Path

from .configuration import EnsureConfiguration
from .files import read_text, run_process, which, write_text
from .hooks import ensure_note, merge_hooks
from .report import Report, change, note, ok, problem
from .templates import CLAUDE_EVENTS, SERVER, mcp_entry


def ensure_claude(settings: EnsureConfiguration, rep: Report) -> None:
    """Merge the existing Claude Code registration and hooks."""
    claude = which(settings, "claude")
    if claude is None and not (settings.claude_json).exists() and not (settings.claude_dir).is_dir():
        note(rep, "Claude Code: not installed, skipped")
        return
    doc, raw = None, read_text(settings.claude_json)
    if raw is not None:
        try:
            doc = json.loads(raw)
        except ValueError:
            note(rep, "Claude Code: ~/.claude.json is being rewritten, will retry on the next run")
            doc = False
    if doc is not False:
        current = (doc or {}).get("mcpServers", {}).get(SERVER) if isinstance(doc, dict) else None
        if (
            isinstance(current, dict)
            and current.get("command") == str(settings.base.bin)
            and current.get("args") == ["mcp"]
        ):
            ok(rep, "Claude Code: MCP server `pc` registered (user scope)")
        else:
            change(rep, "Claude Code: MCP server `pc` registered (user scope)")
            if not rep.check:
                done = False
                if claude:
                    if current is not None:
                        run_process([claude, "mcp", "remove", SERVER, "-s", "user"])
                    code, unused_output = run_process(
                        [claude, "mcp", "add-json", "-s", "user", SERVER, json.dumps(mcp_entry(settings))]
                    )
                    try:
                        check = json.loads(read_text(settings.claude_json) or "{}").get("mcpServers", {}).get(SERVER)
                    except ValueError:
                        check = None
                    done = code == 0 and isinstance(check, dict) and check.get("command") == str(settings.base.bin)
                if not done:  # no CLI (or it failed): edit the file directly
                    fresh = read_text(settings.claude_json)
                    try:
                        d = json.loads(fresh) if fresh else {}
                    except ValueError:
                        d = None
                    if isinstance(d, dict) and not Path(str(settings.claude_json) + ".lock").exists():
                        d.setdefault("mcpServers", {})[SERVER] = mcp_entry(settings)
                        write_text(settings.claude_json, json.dumps(d, indent=2, ensure_ascii=False) + "\n", 0o600)
                    else:
                        problem(rep, "Claude Code: could not register the MCP server (config busy); will retry")
    raw = read_text(settings.claude_settings)
    try:
        st = json.loads(raw) if raw and raw.strip() else {}
        if not isinstance(st, dict):
            raise ValueError("not an object")
    except ValueError as e:
        problem(rep, f"Claude Code: {settings.claude_settings} is not valid JSON ({e}); left untouched")
        st = None
    if st is not None:
        changed = []
        raw_perms = st.get("permissions")
        perms = raw_perms if isinstance(raw_perms, dict) else {}
        raw_allow = perms.get("allow")
        allow = raw_allow if isinstance(raw_allow, list) else []
        rule = f"mcp__{SERVER}"
        blocked = [r for key in ("deny", "ask") for r in (perms.get(key) or []) if str(r).startswith(rule)]
        if blocked:
            note(rep, f"Claude Code: you have explicit deny/ask rules for {rule} ({', '.join(blocked)}); respected")
        elif rule not in allow:
            allow.append(rule)
            perms["allow"] = allow
            st["permissions"] = perms
            changed.append("permission to use the pc tools without prompts")
        if merge_hooks(settings, st, CLAUDE_EVENTS):
            changed.append("hooks (session start/end, prompt, tool calls, notifications, stop)")
        if changed:
            change(rep, "Claude Code: " + " and ".join(changed))
            if not rep.check:
                write_text(settings.claude_settings, json.dumps(st, indent=2, ensure_ascii=False) + "\n")
        else:
            ok(rep, "Claude Code: permissions and hooks")
    ensure_note(settings.claude_md, rep, "Claude Code")
