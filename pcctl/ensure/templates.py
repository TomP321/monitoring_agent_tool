"""Managed configuration text and hook event definitions."""

from types import MappingProxyType
from typing import Any

from .configuration import EnsureConfiguration

type Wire = dict[str, Any]

SERVER = "pc"


TOML_BEGIN = "# >>> pcctl (managed by `pcctl ensure`; edits inside this block are overwritten) >>>"
TOML_END = "# <<< pcctl <<<"
MD_BEGIN = "<!-- pcctl:begin (managed by `pcctl ensure`) -->"
MD_END = "<!-- pcctl:end -->"
NOTE = f"""{MD_BEGIN}
## Desktop control and hardware telemetry (pcctl)

This machine has `pcctl` installed: it lets you see the screen, use mouse and keyboard, manage windows, read
the clipboard and monitor CPU/RAM/GPU/VRAM/temperatures on the user's GNOME/Wayland desktop.
- Use the MCP server `pc` (tools: screenshot, record, click, move, drag, scroll, type, key, actions,
  clipboard, windows, perf). Screenshot first, then act using pixel coordinates of the returned image.
- Work on the monitor set aside for agents: leave `monitor` out (it is the second monitor here) and move the
  windows you need onto it; the user keeps the other one, and the coloured band frames only the monitor you
  use. Touch another monitor only when the user asks or the task is there.
- The same features exist as a shell command: `pcctl --help` (useful if the MCP tools are not loaded).
- Do not improvise with xdotool/ydotool/gnome-screenshot/portals: they do not work here; pcctl does.
- If something looks broken run `pcctl doctor`; `pcctl ensure` repairs the installation.
- Other agents may be working on this PC at the same time: `pcctl agents` shows who is running and on what,
  `pcctl log` what was done (commands, file changes, desktop use). Your own activity is recorded there too.
{MD_END}"""

HOOKS = MappingProxyType(
    {
        "SessionStart": ("session-start", 8),
        "UserPromptSubmit": ("prompt", 4),
        "PreToolUse": ("pre-tool", 4),
        "PostToolUse": ("post-tool", 4),
        "Stop": ("stop", 4),
        "SessionEnd": ("session-end", 3),
    }
)
# Events only Claude Code has: a tool call that failed, and "the agent is waiting for you".
CLAUDE_EVENTS = MappingProxyType(dict(HOOKS, PostToolUseFailure=("tool-failed", 4), Notification=("notify", 4)))
CODEX_EVENTS = HOOKS


def mcp_entry(settings: EnsureConfiguration) -> Wire:
    """Return the Claude registration entry."""
    return {"type": "stdio", "command": str(settings.base.bin), "args": ["mcp"], "env": {}}


def codex_entry(settings: EnsureConfiguration) -> Wire:
    """Return the Codex registration entry."""
    return {
        "command": str(settings.base.bin),
        "args": ["mcp"],
        "startup_timeout_sec": 20,
        "tool_timeout_sec": 120,
        "default_tools_approval_mode": "approve",
    }


def units(settings: EnsureConfiguration) -> dict[str, str]:
    """Render the managed systemd units."""
    return {
        "pcctld.service": f"""[Unit]
Description=pcctl desktop control daemon (screen, input and performance for AI agents)
PartOf=graphical-session.target
After=graphical-session.target

[Service]
ExecStart={settings.base.bin!s} daemon
Restart=on-failure
RestartSec=2

[Install]
WantedBy=graphical-session.target
""",
        "pcctl-ensure.service": f"""[Unit]
Description=pcctl: keep Claude Code and Codex registration in place

[Service]
Type=oneshot
# Agents rewrite their config in bursts: let things settle before looking.
ExecStartPre=/usr/bin/sleep 8
ExecStart={settings.base.bin!s} ensure --quiet
""",
        "pcctl-ensure.path": f"""[Unit]
Description=pcctl: watch agent configuration files

[Path]
PathChanged={settings.claude_json}
PathChanged={settings.claude_settings}
PathChanged={settings.codex_toml}
PathChanged={settings.codex_hooks}
Unit=pcctl-ensure.service

[Install]
WantedBy=default.target
""",
        "pcctl-ensure.timer": """[Unit]
Description=pcctl: periodic registration check

[Timer]
OnStartupSec=25
OnUnitActiveSec=30min
Unit=pcctl-ensure.service

[Install]
WantedBy=timers.target
""",
    }


def launcher_text(settings: EnsureConfiguration) -> str:
    """Render the applications-menu launcher."""
    return f"""[Desktop Entry]
Type=Application
Name=Agenti
GenericName=AI agents monitor
Comment=Follow the AI agents working on this PC: what they run, change and do on the desktop
Comment[it]=Segui gli agenti AI al lavoro su questo PC: comandi, modifiche ai file, uso del desktop
Exec={settings.base.bin!s} panel
Icon={settings.base.root / "data" / "pcctl-panel.svg"}
Terminal=false
Categories=System;Monitor;
Keywords=agent;agenti;claude;codex;pcctl;monitor;
StartupWMClass=local.pcctl.Panel
StartupNotify=true
"""
