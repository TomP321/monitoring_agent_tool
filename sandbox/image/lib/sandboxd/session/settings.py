"""Desktop settings and session environment."""

import contextlib
import json
import os
import re
import subprocess
import time
from pathlib import Path

from .context import Session, say

GSETTINGS = (
    ("org.gnome.shell", "enabled-extensions", "['pcctl@local']"),
    ("org.gnome.shell", "disable-user-extensions", "false"),
    ("org.gnome.shell", "welcome-dialog-last-shown-version", "'999'"),
    ("org.gnome.shell", "start-in-overview", "false"),
    ("org.gnome.desktop.interface", "enable-animations", "false"),
    ("org.gnome.desktop.interface", "enable-hot-corners", "false"),
    ("org.gnome.desktop.session", "idle-delay", "uint32 0"),
    ("org.gnome.desktop.screensaver", "lock-enabled", "false"),
    ("org.gnome.desktop.screensaver", "idle-activation-enabled", "false"),
    ("org.gnome.desktop.lockdown", "disable-lock-screen", "true"),
    ("org.gnome.desktop.notifications", "show-in-lock-screen", "false"),
    ("org.gnome.mutter", "check-alive-timeout", "uint32 60000"),
    ("org.gnome.desktop.interface", "cursor-size", "36"),
)


def apply_settings(state: Session) -> None:
    """Apply the desktop settings."""
    if not state.config.desktop:
        register_agents(state)
        return
    for schema, key, value in GSETTINGS:
        r = subprocess.run(["gsettings", "set", schema, key, value], capture_output=True, text=True, timeout=20)
        if r.returncode != 0:
            say(state, f"gsettings {schema} {key}: {r.stderr.strip() or 'failed'}")
    register_agents(state)


def attach_accounts(state: Session) -> None:
    """Attach accounts and update the session environment."""
    if not state.config.accounts:
        return
    out = str(Path(state.config.runtime) / "accounts.env")
    try:
        r = subprocess.run(
            [state.config.accounts, "apply"],
            env={**os.environ, "SANDBOX_ENV_OUT": out},
            capture_output=True,
            text=True,
            timeout=120,
        )
        for line in (r.stdout + r.stderr).splitlines():
            say(state, line, "accounts")
        with Path(out).open(encoding="utf-8") as f:
            for line in f:
                k, sep, v = line.rstrip("\n").partition("=")
                if sep and k:
                    os.environ[k] = state.attached_env[k] = v
    except (OSError, subprocess.SubprocessError) as e:
        say(state, f"accounts: {e}")
    finally:
        with contextlib.suppress(OSError):
            Path(out).unlink()


def register_agents(state: Session) -> None:
    """Register pcctl with the agents."""
    for folder in ("work", str(Path("Videos") / "pcctl")):
        (Path(state.config.home) / folder).mkdir(exist_ok=True, parents=True)
    config_home = state.attached_env.get("XDG_CONFIG_HOME", state.config.config_home) or str(
        Path(state.config.home) / ".config"
    )
    cfg = Path(config_home) / "pcctl/config.json"
    try:
        with cfg.open(encoding="utf-8") as f:
            current = json.load(f)
    except (OSError, ValueError):
        current = {}
    wanted = {
        "default_monitor": 0,
        "idle_close_s": 0,
        "task_cast": True,
        "pointer_glide_ms": int(
            state.attached_env.get("SANDBOX_POINTER_GLIDE_MS", state.config.pointer_glide_ms) or 300
        ),
        "task_window": {"0": False, "off": False, "false": False, "1": True, "on": True, "true": True}.get(
            (state.attached_env.get("SANDBOX_TASK_WINDOW", state.config.task_window) or "maximized").lower(),
            "maximized",
        ),
    }
    merged = {**wanted, **current}
    if not state.config.desktop:
        merged["task_window"] = False
    if merged != current:
        cfg.parent.mkdir(exist_ok=True, parents=True)
        with cfg.open("w", encoding="utf-8") as f:
            json.dump(merged, f, indent=2)
            f.write("\n")
    try:
        r = subprocess.run([state.config.pcctl, "ensure", "--quiet"], capture_output=True, text=True, timeout=180)
        for line in (r.stdout + r.stderr).splitlines():
            if "systemd" not in line:
                say(state, line, "ensure")
    except (OSError, subprocess.SubprocessError) as e:
        say(state, f"pcctl ensure: {e}")


def x_display(state: Session, line: str) -> None:
    """Update the X display from Mutter output."""
    m = re.search(r"Using public X11 display (:\d+)", line)
    if m and os.environ.get("DISPLAY") != m.group(1):
        os.environ["DISPLAY"] = state.session_env["DISPLAY"] = m.group(1)
        write_env_file(state)


def x_authority(state: Session) -> None:
    """Set the Xwayland authentication file."""
    files = sorted([str(p) for p in Path(state.config.runtime).glob(".mutter-Xwaylandauth.*")], key=os.path.getmtime)
    if files and os.environ.get("XAUTHORITY") != files[-1]:
        os.environ["XAUTHORITY"] = state.session_env["XAUTHORITY"] = files[-1]
        write_env_file(state)


def settle_desktop(state: Session) -> None:
    """Prepare the desktop for its first input."""
    w, unused_separator, h = state.config.resolution.partition("@")[0].partition("x")
    time.sleep(1.0)
    for cmd in (["move", str(int(w) // 2), str(int(h) // 2)], ["key", "shift"]):
        subprocess.run([state.config.pcctl, *cmd], capture_output=True, timeout=60)


def write_env_file(state: Session) -> None:
    """Write the environment for shells outside the session."""
    keep = dict(state.session_env)
    for k in (
        "ANTHROPIC_API_KEY",
        "CLAUDE_CODE_OAUTH_TOKEN",
        "OPENAI_API_KEY",
        "LIBGL_ALWAYS_SOFTWARE",
        "DISABLE_AUTOUPDATER",
        "IS_SANDBOX",
        "SANDBOX_NAME",
        "SANDBOX_AUTONOMOUS",
        "TZ",
    ):
        if os.environ.get(k):
            keep[k] = os.environ[k]
    quote = "'\\''"
    text = "".join(f"export {k}='{v.replace(chr(39), quote)}'\n" for k, v in sorted(keep.items()))
    fd = os.open(state.config.env_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text)
