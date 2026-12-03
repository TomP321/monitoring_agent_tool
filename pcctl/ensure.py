"""`pcctl ensure`: make the tool permanently available to Claude Code and Codex, and keep it that way.

Idempotent and safe to run any number of times: every step first checks the current state and writes only
when something is missing or different. A systemd path unit re-runs it whenever an agent's configuration file
is created or rewritten (update, reinstall, reset), and a timer re-runs it at login, so the registration heals
itself. All state lives outside ~/.claude and ~/.codex.

What it manages
  ~/.local/bin/pcctl                      symlink to this checkout
  ~/.config/systemd/user/pcctl*.{service,path,timer}
  ~/.claude.json                          mcpServers.pc            (user scope, via `claude mcp add-json`)
  ~/.claude/settings.json                 permissions.allow += mcp__pc ; hooks that report performance changes
  ~/.claude/CLAUDE.md, ~/.codex/AGENTS.md short managed note
  ~/.codex/config.toml                    [mcp_servers.pc]         (managed block, validated with codex itself)
  ~/.codex/hooks.json                     same hooks as Claude Code
  GNOME Shell extension pcctl@local       symlinked and enabled (loads at the next login)
"""

import json
import os
import re
import shutil
import subprocess
import sys
import time

from . import __version__
from . import configuration as config

HOME = config.HOME
BIN = config.BIN
SERVER = "pc"
EXT_UUID = "pcctl@local"

CLAUDE_JSON = os.path.join(HOME, ".claude.json")
CLAUDE_DIR = os.path.join(HOME, ".claude")
CLAUDE_SETTINGS = os.path.join(CLAUDE_DIR, "settings.json")
CLAUDE_MD = os.path.join(CLAUDE_DIR, "CLAUDE.md")
CODEX_DIR = os.environ.get("CODEX_HOME") or os.path.join(HOME, ".codex")
CODEX_TOML = os.path.join(CODEX_DIR, "config.toml")
CODEX_HOOKS = os.path.join(CODEX_DIR, "hooks.json")
CODEX_MD = os.path.join(CODEX_DIR, "AGENTS.md")
SYSTEMD_DIR = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.join(HOME, ".config"), "systemd", "user")
EXT_DIR = os.path.join(
    os.environ.get("XDG_DATA_HOME") or os.path.join(HOME, ".local", "share"), "gnome-shell", "extensions", EXT_UUID
)

MCP_ENTRY = {"type": "stdio", "command": BIN, "args": ["mcp"], "env": {}}
CODEX_ENTRY = {
    "command": BIN,
    "args": ["mcp"],
    "startup_timeout_sec": 20,
    "tool_timeout_sec": 120,
    "default_tools_approval_mode": "approve",
}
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

HOOKS = {
    "SessionStart": ("session-start", 8),
    "UserPromptSubmit": ("prompt", 4),
    "PreToolUse": ("pre-tool", 4),
    "PostToolUse": ("post-tool", 4),
    "Stop": ("stop", 4),
    "SessionEnd": ("session-end", 3),
}
# Events only Claude Code has: a tool call that failed, and "the agent is waiting for you".
CLAUDE_EVENTS = dict(HOOKS, PostToolUseFailure=("tool-failed", 4), Notification=("notify", 4))
CODEX_EVENTS = HOOKS


class Report:
    def __init__(self, quiet=False, check=False):
        self.quiet, self.check = quiet, check
        self.changed, self.problems, self.lines = [], [], []

    def ok(self, what):
        self.lines.append(("ok", what))

    def change(self, what):
        self.changed.append(what)
        self.lines.append(("would fix" if self.check else "fixed", what))

    def problem(self, what):
        self.problems.append(what)
        self.lines.append(("PROBLEM", what))

    def note(self, what):
        self.lines.append(("note", what))


# ---------------------------------------------------------------------------- helpers
def _read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        return None


def _write(path, text, mode=None):
    """Atomic replace that keeps the original file mode (these files may hold credentials-adjacent data)."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if mode is None:
        try:
            mode = os.stat(path).st_mode & 0o777
        except FileNotFoundError:
            mode = 0o644
    tmp = f"{path}.pcctl-tmp-{os.getpid()}"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _which(name):
    path = os.pathsep.join(
        [
            os.environ.get("PATH", ""),
            os.path.join(HOME, ".local", "bin"),
            os.path.join(HOME, ".claude", "local"),
            os.path.join(HOME, ".npm-global", "bin"),
            "/usr/local/bin",
            "/opt/homebrew/bin",
        ]
    )
    return shutil.which(name, path=path)


def _run(cmd, timeout=40, env=None):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL, env=env)
        return r.returncode, (r.stdout + r.stderr).strip()
    except (OSError, subprocess.SubprocessError) as e:
        return 127, str(e)


def _hook_cmd(arg):
    return f"{BIN} hook {arg}"


def _merge_hooks(doc, wanted=None):
    """Insert/refresh our hooks inside a Claude/Codex style hooks mapping. Returns True if changed."""
    wanted = HOOKS if wanted is None else wanted
    hooks = doc.get("hooks")
    if not isinstance(hooks, dict):
        hooks = {}
    changed = False
    for event, (arg, timeout) in wanted.items():
        want = {"type": "command", "command": _hook_cmd(arg), "timeout": timeout}
        groups = hooks.get(event)
        if not isinstance(groups, list):
            groups = []
        found = False
        for g in list(groups):
            inner = g.get("hooks") if isinstance(g, dict) else None
            if not isinstance(inner, list):
                continue
            for i, h in enumerate(list(inner)):
                if (
                    isinstance(h, dict)
                    and "pcctl" in str(h.get("command", ""))
                    and " hook " in str(h.get("command", ""))
                ):
                    if found:  # duplicate of ours: drop it
                        inner.remove(h)
                        changed = True
                    elif h != want:
                        inner[i] = want
                        found = changed = True
                    else:
                        found = True
            if not inner:
                groups.remove(g)
                changed = True
        if not found:
            groups.append({"hooks": [want]})
            changed = True
        hooks[event] = groups
    if changed or doc.get("hooks") is not hooks:
        doc["hooks"] = hooks
    return changed


def _ensure_note(path, rep, label):
    text = _read(path)
    if text is None:
        new = NOTE + "\n"
    elif MD_BEGIN in text and MD_END in text:
        new = re.sub(re.escape(MD_BEGIN) + r".*?" + re.escape(MD_END), lambda _m: NOTE, text, flags=re.S)
    else:
        new = text.rstrip("\n") + ("\n\n" if text.strip() else "") + NOTE + "\n"
    if new == text:
        rep.ok(f"{label}: note present")
        return
    rep.change(f"{label}: note written to {path}")
    if not rep.check:
        _write(path, new)


# ---------------------------------------------------------------------------- local pieces
def ensure_link(rep):
    link = os.path.join(HOME, ".local", "bin", "pcctl")
    try:
        if os.path.realpath(link) == os.path.realpath(BIN) and os.access(BIN, os.X_OK):
            rep.ok("command: ~/.local/bin/pcctl")
            return
    except OSError:
        pass
    rep.change("command: ~/.local/bin/pcctl symlink")
    if rep.check:
        return
    os.makedirs(os.path.dirname(link), exist_ok=True)
    if not os.access(BIN, os.X_OK):  # an installation owned by root (an image) is executable already
        os.chmod(BIN, 0o755)
    if os.path.lexists(link):
        os.unlink(link)
    os.symlink(BIN, link)


UNITS = {
    "pcctld.service": f"""[Unit]
Description=pcctl desktop control daemon (screen, input and performance for AI agents)
PartOf=graphical-session.target
After=graphical-session.target

[Service]
ExecStart={BIN} daemon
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
ExecStart={BIN} ensure --quiet
""",
    "pcctl-ensure.path": f"""[Unit]
Description=pcctl: watch agent configuration files

[Path]
PathChanged={CLAUDE_JSON}
PathChanged={CLAUDE_SETTINGS}
PathChanged={CODEX_TOML}
PathChanged={CODEX_HOOKS}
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


def ensure_systemd(rep):
    if not shutil.which("systemctl"):
        rep.problem("systemd: systemctl not found; the daemon will be started on demand instead")
        return
    changed = False
    for name, body in UNITS.items():
        path = os.path.join(SYSTEMD_DIR, name)
        if _read(path) != body:
            changed = True
            rep.change(f"systemd: {name}")
            if not rep.check:
                _write(path, body, 0o644)
    if rep.check:
        if not changed:
            rep.ok("systemd: unit files")
        return
    if changed:
        _run(["systemctl", "--user", "daemon-reload"])
    for unit in ("pcctld.service", "pcctl-ensure.path", "pcctl-ensure.timer"):
        code, _ = _run(["systemctl", "--user", "is-enabled", unit])
        if code != 0:
            c2, out = _run(["systemctl", "--user", "enable", unit])
            (rep.change if c2 == 0 else rep.problem)(f"systemd: enable {unit}" + ("" if c2 == 0 else f": {out}"))
        code, _ = _run(["systemctl", "--user", "is-active", unit])
        if code != 0:
            c2, out = _run(["systemctl", "--user", "start", unit])
            (rep.change if c2 == 0 else rep.problem)(f"systemd: start {unit}" + ("" if c2 == 0 else f": {out}"))
    if not changed:
        rep.ok("systemd: daemon, watcher and timer enabled")


def ensure_extension(rep):
    src = os.path.join(config.ROOT, "extension", EXT_UUID)
    if not os.path.isfile(os.path.join(src, "extension.js")):
        rep.problem("extension: source missing in the checkout")
        return
    if not shutil.which("gnome-shell"):
        rep.note("extension: GNOME Shell not found, skipped")
        return
    if os.path.realpath(EXT_DIR) != os.path.realpath(src):
        rep.change(f"extension: linked {EXT_DIR}")
        if not rep.check:
            os.makedirs(os.path.dirname(EXT_DIR), exist_ok=True)
            if os.path.islink(EXT_DIR):
                os.unlink(EXT_DIR)
            elif os.path.exists(EXT_DIR):
                shutil.rmtree(EXT_DIR)
            os.symlink(src, EXT_DIR)
    code, out = _run(["gsettings", "get", "org.gnome.shell", "enabled-extensions"])
    if code != 0:
        rep.problem(f"extension: cannot read enabled-extensions ({out})")
        return
    enabled = re.findall(r"'([^']*)'", out)
    if EXT_UUID not in enabled:
        rep.change("extension: enabled (takes effect at the next login)")
        if not rep.check:
            value = "[" + ", ".join(f"'{e}'" for e in enabled + [EXT_UUID]) + "]"
            _run(["gsettings", "set", "org.gnome.shell", "enabled-extensions", value])
    code, out = _run(
        [
            "gdbus",
            "call",
            "--session",
            "--dest",
            "org.gnome.Shell",
            "--object-path",
            "/local/pcctl/Shell",
            "--method",
            "org.freedesktop.DBus.Properties.Get",
            "local.pcctl.Shell",
            "Version",
        ],
        timeout=5,
    )
    if code == 0:
        loaded = re.search(r"uint32 (\d+)", out)
        current = re.search(r"^const VERSION = (\d+);", _read(os.path.join(src, "extension.js")) or "", re.M)
        if loaded and current and int(loaded.group(1)) < int(current.group(1)):
            rep.note(
                f"extension: the running shell still has version {loaded.group(1)}; version "
                f"{current.group(1)} (the band on the monitor in use only, not on all of them) loads at the next logout/login"
            )
        else:
            rep.ok("extension: loaded in the running shell")
    else:
        rep.note(
            "extension: installed, becomes active after the next logout/login "
            "(until then `windows` is unavailable; everything else works)"
        )


# ---------------------------------------------------------------------------- Claude Code
def ensure_claude(rep):
    claude = _which("claude")
    if claude is None and not os.path.exists(CLAUDE_JSON) and not os.path.isdir(CLAUDE_DIR):
        rep.note("Claude Code: not installed, skipped")
        return
    # 1. MCP server, user scope
    doc, raw = None, _read(CLAUDE_JSON)
    if raw is not None:
        try:
            doc = json.loads(raw)
        except ValueError:
            rep.note("Claude Code: ~/.claude.json is being rewritten, will retry on the next run")
            doc = False
    if doc is not False:
        current = (doc or {}).get("mcpServers", {}).get(SERVER) if isinstance(doc, dict) else None
        if isinstance(current, dict) and current.get("command") == BIN and current.get("args") == ["mcp"]:
            rep.ok("Claude Code: MCP server `pc` registered (user scope)")
        else:
            rep.change("Claude Code: MCP server `pc` registered (user scope)")
            if not rep.check:
                done = False
                if claude:
                    if current is not None:
                        _run([claude, "mcp", "remove", SERVER, "-s", "user"])
                    code, out = _run([claude, "mcp", "add-json", "-s", "user", SERVER, json.dumps(MCP_ENTRY)])
                    try:
                        check = json.loads(_read(CLAUDE_JSON) or "{}").get("mcpServers", {}).get(SERVER)
                    except ValueError:
                        check = None
                    done = code == 0 and isinstance(check, dict) and check.get("command") == BIN
                if not done:  # no CLI (or it failed): edit the file directly
                    fresh = _read(CLAUDE_JSON)
                    try:
                        d = json.loads(fresh) if fresh else {}
                    except ValueError:
                        d = None
                    if isinstance(d, dict) and not os.path.exists(CLAUDE_JSON + ".lock"):
                        d.setdefault("mcpServers", {})[SERVER] = MCP_ENTRY
                        _write(CLAUDE_JSON, json.dumps(d, indent=2, ensure_ascii=False) + "\n", 0o600)
                    else:
                        rep.problem("Claude Code: could not register the MCP server (config busy); will retry")
    # 2. permissions + hooks
    raw = _read(CLAUDE_SETTINGS)
    try:
        st = json.loads(raw) if raw and raw.strip() else {}
        if not isinstance(st, dict):
            raise ValueError("not an object")
    except ValueError as e:
        rep.problem(f"Claude Code: {CLAUDE_SETTINGS} is not valid JSON ({e}); left untouched")
        st = None
    if st is not None:
        changed = []
        perms = st.get("permissions") if isinstance(st.get("permissions"), dict) else {}
        allow = perms.get("allow") if isinstance(perms.get("allow"), list) else []
        rule = f"mcp__{SERVER}"
        blocked = [r for key in ("deny", "ask") for r in (perms.get(key) or []) if str(r).startswith(rule)]
        if blocked:
            rep.note(f"Claude Code: you have explicit deny/ask rules for {rule} ({', '.join(blocked)}); respected")
        elif rule not in allow:
            allow.append(rule)
            perms["allow"] = allow
            st["permissions"] = perms
            changed.append("permission to use the pc tools without prompts")
        if _merge_hooks(st, CLAUDE_EVENTS):
            changed.append("hooks (session start/end, prompt, tool calls, notifications, stop)")
        if changed:
            rep.change("Claude Code: " + " and ".join(changed))
            if not rep.check:
                _write(CLAUDE_SETTINGS, json.dumps(st, indent=2, ensure_ascii=False) + "\n")
        else:
            rep.ok("Claude Code: permissions and hooks")
    _ensure_note(CLAUDE_MD, rep, "Claude Code")


# ---------------------------------------------------------------------------- Codex
def _toml_block():
    lines = [TOML_BEGIN, f"[mcp_servers.{SERVER}]"]
    for k, v in CODEX_ENTRY.items():
        lines.append(f"{k} = {json.dumps(v)}")  # JSON strings/arrays/ints are valid TOML here
    lines.append(TOML_END)
    return "\n".join(lines) + "\n"


def _strip_table(text, name):
    """Remove [name] and [name.*] tables (header up to the next table header) from TOML text."""
    out, skipping = [], False
    head = re.compile(r"^\s*\[\[?\s*([^\]]+?)\s*\]\]?\s*(#.*)?$")
    for line in text.splitlines(keepends=True):
        m = head.match(line)
        if m:
            key = m.group(1).replace('"', "").replace("'", "").replace(" ", "")
            skipping = key == name or key.startswith(name + ".")
        if not skipping:
            out.append(line)
    return "".join(out)


def ensure_codex(rep):
    import tomllib

    codex = _which("codex")
    if codex is None and not os.path.isdir(CODEX_DIR):
        rep.note("Codex: not installed, skipped")
        return
    raw = _read(CODEX_TOML)
    text = raw or ""
    try:
        cfg = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        rep.problem(f"Codex: {CODEX_TOML} is not valid TOML ({e}); left untouched")
        cfg = None
    if cfg is not None:
        if (cfg.get("mcp_servers") or {}).get(SERVER) == CODEX_ENTRY:
            rep.ok("Codex: MCP server `pc` registered")
        else:
            body = re.sub(
                r"\n?" + re.escape(TOML_BEGIN) + r".*?" + re.escape(TOML_END) + r"\n?", "\n", text, flags=re.S
            )
            body = _strip_table(body, f"mcp_servers.{SERVER}").rstrip("\n")
            new = (body + "\n\n" if body.strip() else "") + _toml_block()
            good = False
            try:
                good = (tomllib.loads(new).get("mcp_servers") or {}).get(SERVER) == CODEX_ENTRY
            except tomllib.TOMLDecodeError:
                pass
            if not good:
                rep.problem("Codex: could not produce a valid config.toml; left untouched")
            else:
                rep.change("Codex: MCP server `pc` registered in config.toml")
                if not rep.check:
                    _write(CODEX_TOML, new, 0o600 if raw is None else None)
                    if codex:  # let Codex itself validate; roll back if it objects
                        code, out = _run([codex, "mcp", "get", SERVER], timeout=30)
                        if code != 0:
                            if raw is None:
                                os.unlink(CODEX_TOML)
                            else:
                                _write(CODEX_TOML, raw)
                            rep.problem(f"Codex rejected the new config, rolled back: {out[-300:]}")
    # hooks.json
    raw = _read(CODEX_HOOKS)
    try:
        doc = json.loads(raw) if raw and raw.strip() else {}
        if not isinstance(doc, dict):
            raise ValueError("not an object")
    except ValueError as e:
        rep.problem(f"Codex: {CODEX_HOOKS} is not valid JSON ({e}); left untouched")
        doc = None
    if doc is not None:
        if _merge_hooks(doc, CODEX_EVENTS):
            rep.change(
                "Codex: hooks.json (performance notes, activity journal, end-of-turn signal for the "
                "band; Codex asks you to trust new hooks once via /hooks)"
            )
            if not rep.check:
                _write(CODEX_HOOKS, json.dumps(doc, indent=2, ensure_ascii=False) + "\n")
        else:
            rep.ok("Codex: hooks.json")
        # Codex runs a hook only after the user has approved it: say which ones are still waiting.
        waiting = [
            event
            for event in CODEX_EVENTS
            if f"{CODEX_HOOKS}:{re.sub(r'(?<!^)(?=[A-Z])', '_', event).lower()}:" not in text
        ]
        if waiting and len(waiting) < len(CODEX_EVENTS):
            rep.note(
                f"Codex: the hooks {', '.join(waiting)} wait for your approval (open Codex, type /hooks); "
                "until then Codex activity is recorded when a tool call ends, not while it runs"
            )
        elif waiting:
            rep.note("Codex: the pcctl hooks wait for your approval (open Codex, type /hooks)")
    _ensure_note(CODEX_MD, rep, "Codex")


# ---------------------------------------------------------------------------- launcher
LAUNCHER = os.path.join(
    os.environ.get("XDG_DATA_HOME") or os.path.join(HOME, ".local", "share"),
    "applications",
    "local.pcctl.Panel.desktop",
)
LAUNCHER_TEXT = f"""[Desktop Entry]
Type=Application
Name=Agenti
GenericName=AI agents monitor
Comment=Follow the AI agents working on this PC: what they run, change and do on the desktop
Comment[it]=Segui gli agenti AI al lavoro su questo PC: comandi, modifiche ai file, uso del desktop
Exec={BIN} panel
Icon={os.path.join(config.ROOT, "data", "pcctl-panel.svg")}
Terminal=false
Categories=System;Monitor;
Keywords=agent;agenti;claude;codex;pcctl;monitor;
StartupWMClass=local.pcctl.Panel
StartupNotify=true
"""


def ensure_launcher(rep):
    if _read(LAUNCHER) == LAUNCHER_TEXT:
        rep.ok('panel: launcher "Agenti" in the applications menu')
        return
    rep.change(f"panel: launcher written to {LAUNCHER}")
    if not rep.check:
        _write(LAUNCHER, LAUNCHER_TEXT, 0o644)


# ---------------------------------------------------------------------------- entry points
def _throttled():
    """Guard against a write war with an agent that keeps rewriting its config: max 8 repairs per 10 min."""
    path = os.path.join(config.STATE_DIR, "ensure-writes.json")
    now = time.time()
    try:
        stamps = [t for t in json.loads(_read(path) or "[]") if now - t < 600]
    except ValueError:
        stamps = []
    if len(stamps) >= 8:
        return True, path, stamps
    return False, path, stamps


def _backup_originals():
    """Once, before the first change: keep a copy of the agent files this tool edits in place."""
    dest = os.path.join(config.STATE_DIR, "original-configs")
    if os.path.isdir(dest):
        return
    os.makedirs(dest, mode=0o700)
    for path in (CLAUDE_SETTINGS, CLAUDE_MD, CODEX_TOML, CODEX_HOOKS, CODEX_MD):
        if os.path.isfile(path):
            name = os.path.relpath(path, HOME).replace(os.sep, "__")
            shutil.copy2(path, os.path.join(dest, name))


def run(quiet=False, check=False):
    rep = Report(quiet, check)
    os.makedirs(config.STATE_DIR, mode=0o700, exist_ok=True)
    throttled, stamp_path, stamps = _throttled()
    if throttled and not check and quiet:
        return rep
    if not check:
        _backup_originals()
    for step in (ensure_link, ensure_systemd, ensure_claude, ensure_codex, ensure_extension, ensure_launcher):
        try:
            step(rep)
        except Exception as e:  # one broken step must not prevent the others
            rep.problem(f"{step.__name__}: {type(e).__name__}: {e}")
    if rep.changed and not check:
        stamps.append(time.time())
        try:
            _write(stamp_path, json.dumps(stamps), 0o600)
        except OSError:
            pass
    return rep


def main(quiet=False, check=False):
    rep = run(quiet, check)
    if not quiet or rep.problems:
        for kind, what in rep.lines:
            if quiet and kind in ("ok", "note"):
                continue
            print(f"[{kind}] {what}")
    if quiet and rep.changed:
        print("pcctl ensure: " + "; ".join(rep.changed))
    return 1 if rep.problems else 0


# ---------------------------------------------------------------------------- uninstall
def _ours(hook):
    return (
        isinstance(hook, dict) and "pcctl" in str(hook.get("command", "")) and " hook " in str(hook.get("command", ""))
    )


def _drop_hooks(doc):
    """Take our hooks out of a Claude/Codex style hooks mapping, leaving everybody else's. True if any was there."""
    hooks = doc.get("hooks")
    if not isinstance(hooks, dict):
        return False
    changed = False
    for event, groups in list(hooks.items()):
        if not isinstance(groups, list):
            continue
        for g in list(groups):
            inner = g.get("hooks") if isinstance(g, dict) else None
            if not isinstance(inner, list) or not any(_ours(h) for h in inner):
                continue
            changed = True
            g["hooks"] = [h for h in inner if not _ours(h)]
            if not g["hooks"]:
                groups.remove(g)
        if not groups:
            del hooks[event]
    if changed and not hooks:
        del doc["hooks"]
    return changed


def _drop_json(path, rep, label, edit):
    """Apply `edit(doc) -> changed` to a JSON file; a file that is not valid JSON is left alone."""
    raw = _read(path)
    if not raw or not raw.strip():
        return
    try:
        doc = json.loads(raw)
        if not isinstance(doc, dict):
            raise ValueError("not an object")
    except ValueError as e:
        rep.problem(f"{label}: {path} is not valid JSON ({e}); left untouched")
        return
    if edit(doc):
        rep.change(f"{label}: pcctl entries removed from {path}")
        if not rep.check:
            _write(path, json.dumps(doc, indent=2, ensure_ascii=False) + "\n")


def _drop_note(path, rep, label):
    text = _read(path)
    if text and MD_BEGIN in text and MD_END in text:
        rep.change(f"{label}: note removed from {path}")
        if not rep.check:
            new = re.sub(r"\n*" + re.escape(MD_BEGIN) + r".*?" + re.escape(MD_END) + r"\n?", "\n", text, flags=re.S)
            _write(path, new.lstrip("\n"))


def uninstall(rep):
    """The reverse of ensure: everything it registered, and nothing else. The sources, the journal and the
    settings (~/.config/pcctl, ~/.local/state/pcctl) stay; the summary says where they are."""
    units = ("pcctld.service", "pcctl-ensure.path", "pcctl-ensure.timer", "pcctl-ensure.service")
    present = [u for u in units if os.path.exists(os.path.join(SYSTEMD_DIR, u))]
    if present:
        rep.change("systemd: daemon, watcher and timer stopped and removed")
        if not rep.check:
            if _which("systemctl"):
                _run(
                    [
                        "systemctl",
                        "--user",
                        "disable",
                        "--now",
                        "pcctld.service",
                        "pcctl-ensure.path",
                        "pcctl-ensure.timer",
                    ]
                )
            for u in present:
                os.remove(os.path.join(SYSTEMD_DIR, u))
            if _which("systemctl"):
                _run(["systemctl", "--user", "daemon-reload"])

    def claude_json(doc):
        servers = doc.get("mcpServers")
        return isinstance(servers, dict) and servers.pop(SERVER, None) is not None

    def claude_settings(doc):
        changed = _drop_hooks(doc)
        perms = doc.get("permissions")
        if isinstance(perms, dict) and isinstance(perms.get("allow"), list) and f"mcp__{SERVER}" in perms["allow"]:
            perms["allow"].remove(f"mcp__{SERVER}")
            changed = True
        return changed

    _drop_json(CLAUDE_JSON, rep, "Claude Code", claude_json)
    _drop_json(CLAUDE_SETTINGS, rep, "Claude Code", claude_settings)
    _drop_note(CLAUDE_MD, rep, "Claude Code")

    text = _read(CODEX_TOML)
    if text and TOML_BEGIN in text and TOML_END in text:
        rep.change(f"Codex: MCP server `{SERVER}` removed from {CODEX_TOML}")
        if not rep.check:
            _write(
                CODEX_TOML,
                re.sub(
                    r"\n?" + re.escape(TOML_BEGIN) + r".*?" + re.escape(TOML_END) + r"\n?", "\n", text, flags=re.S
                ).lstrip("\n"),
            )
    _drop_json(CODEX_HOOKS, rep, "Codex", _drop_hooks)
    _drop_note(CODEX_MD, rep, "Codex")

    link = os.path.join(HOME, ".local", "bin", "pcctl")
    for label, path in (
        ("panel: launcher", LAUNCHER),
        ("extension: link", EXT_DIR),
        ("command: ~/.local/bin/pcctl", link),
    ):
        if os.path.islink(path) or os.path.isfile(path):
            rep.change(f"{label} removed")
            if not rep.check:
                os.remove(path)
    return rep


def uninstall_main(check=False):
    rep = uninstall(Report(check=check))
    for kind, what in rep.lines:
        print(f"[{'removed' if kind == 'fixed' else 'would remove' if kind == 'would fix' else kind}] {what}")
    if not rep.changed:
        print("Nothing of pcctl is installed here.")
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    print(
        f"Left in place: the sources ({root}), the settings (~/.config/pcctl) and the journal "
        "(~/.local/state/pcctl). Delete them by hand if you want them gone."
    )
    return 1 if rep.problems else 0


def doctor():
    """Human-readable health check of every layer, including a live capture."""
    print(f"pcctl {__version__} — {config.ROOT}")
    rep = run(quiet=True, check=True)
    for kind, what in rep.lines:
        print(f"[{kind}] {what}")
    from .client import Client

    try:
        c = Client("doctor")
        st = c.call("status")
        print(
            f"[ok] daemon: pid {st['pid']}, up {st['uptime_s']} s, session "
            f"{'open' if st['session_open'] else 'idle (opens on demand)'}"
        )
        t0 = time.monotonic()
        shot = c.call("screenshot", encode="none")
        print(
            f"[ok] capture: monitor {shot['monitor']} {shot['monitor_size'][0]}x{shot['monitor_size'][1]} -> "
            f"{shot['width']}x{shot['height']} {shot['mime']} in {(time.monotonic() - t0) * 1000:.0f} ms"
        )
        for m in shot["monitors"]:
            print(
                f"     monitor {m['index']}: {m['connector']} {m['width']}x{m['height']} at ({m['x']},{m['y']}) "
                f"scale {m['scale']}{' primary' if m['primary'] else ''}"
            )
        print(
            f"[{'ok' if st['keymap_lookup'] else 'note'}] keyboard: layout lookup "
            f"{'available' if st['keymap_lookup'] else 'unavailable (Latin assumed)'}, active group {st['layout_group']}"
        )
        if st["perf"]:
            print("[ok] performance: " + c.call("perf", kind="snapshot")["text"].replace("\n", "\n     "))
        else:
            print(f"[PROBLEM] performance sampler not running: {st.get('perf_error')}")
            rep.problems.append("perf")
        ov = st.get("overlay") or {}
        if not ov.get("enabled"):
            print("[note] band: switched off in the configuration (overlay: false)")
        elif ov.get("in_screenshots_until_login"):
            print(
                "[note] band: working; until the next logout/login (which loads the newer extension) "
                "agents also see it in their screenshots"
            )
        elif ov.get("supported") and not ov.get("per_monitor"):
            print(
                "[note] band: working, on every monitor at once; after the next logout/login (which loads the "
                "newer extension) only on the monitor an agent is using"
            )
        elif ov.get("supported"):
            print(
                f"[ok] band: ready ({', '.join(f'{k} {v}' for k, v in ov['colors'].items())}; try `pcctl overlay show`)"
            )
        else:
            print("[note] band: needs the updated GNOME extension, active after the next logout/login")
        jr = st.get("journal") or {}
        if jr.get("failing"):
            print(f"[PROBLEM] activity journal: cannot write {jr.get('path')}; operations are not being recorded")
            rep.problems.append("journal")
        elif jr.get("enabled"):
            print(
                f"[ok] activity journal: {jr.get('path')} (read it with `pcctl log`"
                f"{'' if jr.get('text') else '; typed text, commands and prompts are not recorded'}"
                f"{'' if jr.get('tools', True) else '; desktop use only'})"
            )
            try:
                found = c.call("agents")["agents"]
                print(
                    f"[ok] agents: {len(found)} running"
                    + (f" ({', '.join(a['key'] for a in found[:6])})" if found else "")
                    + "; see `pcctl agents`, `pcctl panel`"
                )
            except Exception as e:
                print(f"[PROBLEM] agents: {e} (restart the daemon: systemctl --user restart pcctld)")
                rep.problems.append("agents")
        else:
            print("[note] activity journal: switched off in the configuration (journal: false)")
        if st.get("config_error"):
            print(f"[PROBLEM] config: {st['config_error']}")
    except Exception as e:
        print(f"[PROBLEM] daemon: {e}")
        rep.problems.append("daemon")
    pending = [w for k, w in rep.lines if k == "would fix"]
    if pending:
        print("\nRun `pcctl ensure` to apply the fixes listed above.")
    return 1 if rep.problems or pending else 0


if __name__ == "__main__":
    sys.exit(main())
