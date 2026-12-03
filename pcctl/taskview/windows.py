"""Launch configured terminal views."""

import os
import subprocess
from collections.abc import Mapping
from importlib import import_module

from .. import configuration as config
from .casting import cast_path


def open_window(d: str, n: int, env: Mapping[str, str] | None = None) -> subprocess.Popen[bytes] | None:
    """Launch the configured terminal view or recording, without failing the task."""
    try:
        cfg = config.load()
        if cfg.get("task_cast"):
            subprocess.Popen(
                [config.BIN, "task-view", d, str(n), "--cast", cast_path(d, n)],
                cwd=d,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
    except Exception:
        pass
    try:
        cfg = config.load()
        if not cfg.get("task_window"):
            return None
        argv = [config.BIN, "task-view", d, str(n), "--window", "--linger", str(cfg.get("task_window_linger_s", 20))]
        if cfg.get("task_window") == "maximized":
            argv.append("--maximize")
        return subprocess.Popen(
            argv,
            cwd=d,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except Exception:
        return None


def window(d: str, n: int, linger: float, *, maximize: bool) -> int:
    """Show the view in a GTK/VTE window that closes when its child exits."""
    gi = import_module("gi")

    gi.require_version("Gtk", "3.0")
    gi.require_version("Vte", "2.91")
    GLib, Gtk, Pango, Vte = (import_module(f"gi.repository.{name}") for name in ("GLib", "Gtk", "Pango", "Vte"))

    settings = Gtk.Settings.get_default()
    if settings:
        settings.set_property("gtk-application-prefer-dark-theme", True)  # noqa: FBT003 - GI positional property value

    folder_name = os.path.basename(d)  # noqa: PTH119 - preserve trailing-slash behavior
    win = Gtk.Window(title=f"Agent · {folder_name} · message {n}")
    win.set_wmclass("pcctl-task", "pcctl-task")
    win.set_default_size(1280, 800)
    term = Vte.Terminal()
    term.set_font(Pango.FontDescription(f"Monospace {config.load().get('task_window_font_pt', 13)}"))
    term.set_scrollback_lines(20000)
    term.set_cursor_blink_mode(Vte.CursorBlinkMode.OFF)
    scroll = Gtk.ScrolledWindow()
    scroll.add(term)
    win.add(scroll)
    win.connect("destroy", Gtk.main_quit)
    term.connect("child-exited", lambda *unused_args: Gtk.main_quit())
    env = [f"{k}={v}" for k, v in os.environ.items() if k not in ("COLUMNS", "LINES")] + ["TERM=xterm-256color"]
    term.spawn_async(
        Vte.PtyFlags.DEFAULT,
        d,
        [config.BIN, "task-view", d, str(n), "--linger", str(linger)],
        env,
        GLib.SpawnFlags.DEFAULT,
        None,
        None,
        -1,
        None,
        None,
    )
    if maximize:
        win.maximize()
    win.show_all()
    Gtk.main()
    return 0
