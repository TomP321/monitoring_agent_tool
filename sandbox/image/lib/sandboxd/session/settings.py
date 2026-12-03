import contextlib
import json
import os
import re
import subprocess
import time
from pathlib import Path

from .context import Context

GSETTINGS = [
    ("org.gnome.shell", "enabled-extensions", "['pcctl@local']"),
    ("org.gnome.shell", "disable-user-extensions", "false"),
    ("org.gnome.shell", "welcome-dialog-last-shown-version", "'999'"),
    ("org.gnome.shell", "start-in-overview", "false"),  # an agent's first keys must not go to its search box
    ("org.gnome.desktop.interface", "enable-animations", "false"),
    # The pointer of a fresh session sits in the top-left corner: with the hot corner on, the first movement
    # opens the overview. An agent aiming near that corner would trigger it too.
    ("org.gnome.desktop.interface", "enable-hot-corners", "false"),
    ("org.gnome.desktop.session", "idle-delay", "uint32 0"),
    ("org.gnome.desktop.screensaver", "lock-enabled", "false"),
    ("org.gnome.desktop.screensaver", "idle-activation-enabled", "false"),
    ("org.gnome.desktop.lockdown", "disable-lock-screen", "true"),
    ("org.gnome.desktop.notifications", "show-in-lock-screen", "false"),
    ("org.gnome.mutter", "check-alive-timeout", "uint32 60000"),  # software rendering: slow is not hung
    ("org.gnome.desktop.interface", "cursor-size", "36"),  # big enough to follow in the screen recordings
]


class Settings(Context):
    def apply_settings(self) -> None:
        if not self.config.desktop:
            self.register_agents()
            return
        for schema, key, value in GSETTINGS:
            r = subprocess.run(["gsettings", "set", schema, key, value], capture_output=True, text=True, timeout=20)
            if r.returncode != 0:
                self.say(f"gsettings {schema} {key}: {r.stderr.strip() or 'failed'}")
        self.register_agents()

    def attach_accounts(self) -> None:
        """Credentials given to this container become environment of the session (see sandbox-accounts)."""
        if not self.config.accounts:
            return
        out = str(Path(self.config.runtime) / "accounts.env")
        try:
            r = subprocess.run(
                [self.config.accounts, "apply"],
                env={**os.environ, "SANDBOX_ENV_OUT": out},
                capture_output=True,
                text=True,
                timeout=120,
            )
            for line in (r.stdout + r.stderr).splitlines():
                self.say(line, "accounts")
            with Path(out).open(encoding="utf-8") as f:
                for line in f:
                    k, sep, v = line.rstrip("\n").partition("=")
                    if sep and k:
                        os.environ[k] = self.attached_env[k] = v
        except (OSError, subprocess.SubprocessError) as e:
            self.say(f"accounts: {e}")
        finally:
            with contextlib.suppress(OSError):
                Path(out).unlink()

    def register_agents(self) -> None:
        """pcctl's own installer: MCP server `pc`, journal hooks and notes for Claude Code and Codex, in the home
        volume (idempotent). One monitor here, so that is the agents' monitor; and nobody to disturb with an open
        remote-desktop session, so it is never closed for idleness (the virtual keyboard and pointer stay)."""
        for folder in ("work", str(Path("Videos") / "pcctl")):  # where agents are told to put things
            (Path(self.config.home) / folder).mkdir(exist_ok=True, parents=True)
        config_home = self.attached_env.get("XDG_CONFIG_HOME", self.config.config_home) or str(
            Path(self.config.home) / ".config"
        )
        cfg = Path(config_home) / "pcctl/config.json"
        # the pointer glides to where it clicks (pointer_glide_ms): in the recordings one sees it travel instead of
        # standing still and reappearing elsewhere; and every task shows its work live in a terminal window
        # (task_window), so the video shows what an agent does even when it works only in its shell (0 = off).
        # Missing keys are added to an existing file, set ones kept.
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
                self.attached_env.get("SANDBOX_POINTER_GLIDE_MS", self.config.pointer_glide_ms) or 300
            ),
            "task_window": {"0": False, "off": False, "false": False, "1": True, "on": True, "true": True}.get(
                (self.attached_env.get("SANDBOX_TASK_WINDOW", self.config.task_window) or "maximized").lower(),
                "maximized",
            ),
        }
        merged = {**wanted, **current}
        if not self.config.desktop:
            merged["task_window"] = False  # no screen to show it on: the terminal recording is the record
        if merged != current:
            cfg.parent.mkdir(exist_ok=True, parents=True)
            with cfg.open("w", encoding="utf-8") as f:
                json.dump(merged, f, indent=2)
                f.write("\n")
        try:
            r = subprocess.run([self.config.pcctl, "ensure", "--quiet"], capture_output=True, text=True, timeout=180)
            for line in (r.stdout + r.stderr).splitlines():
                if "systemd" not in line:  # there is none here, and this process does its job
                    self.say(line, "ensure")
        except (OSError, subprocess.SubprocessError) as e:
            self.say(f"pcctl ensure: {e}")

    def x_display(self, line: str) -> None:
        """Mutter says which X display it opened for Xwayland: programs that are not its children need to know."""
        m = re.search(r"Using public X11 display (:\d+)", line)
        if m and os.environ.get("DISPLAY") != m.group(1):
            os.environ["DISPLAY"] = self.session_env["DISPLAY"] = m.group(1)
            self.write_env_file()

    def x_authority(self) -> None:
        """Mutter protects the X display of Xwayland with a cookie file of its own: X11 programs that are not
        its children (everything an agent starts) need to be told where it is."""
        files = sorted([str(p) for p in Path(self.config.runtime).glob(".mutter-Xwaylandauth.*")], key=os.path.getmtime)
        if files and os.environ.get("XAUTHORITY") != files[-1]:
            os.environ["XAUTHORITY"] = self.session_env["XAUTHORITY"] = files[-1]
            self.write_env_file()

    def settle_desktop(self) -> None:
        """The first pointer event of a fresh session is the one that places the pointer: spend it here, so that
        an agent's first click lands where it aims."""
        w, _, h = self.config.resolution.partition("@")[0].partition("x")
        time.sleep(1.0)  # the shell finishes starting up after its bus names appear
        # ...and the virtual keyboard exists only while pcctl's desktop session is open: an application started
        # while the seat has no keyboard does not see the modifiers held for its first click. So the session is
        # opened here and kept open (idle_close_s 0 in pcctl's configuration, see register_agents).
        for cmd in (["move", str(int(w) // 2), str(int(h) // 2)], ["key", "shift"]):
            subprocess.run([self.config.pcctl, *cmd], capture_output=True, timeout=60)

    def write_env_file(self) -> None:
        """Shells that are not children of this process (docker exec, ssh) read this file to land inside the
        desktop session: its display, its bus, the attached accounts."""
        keep = dict(self.session_env)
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
        fd = os.open(self.config.env_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(text)
