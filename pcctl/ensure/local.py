"""Local command, unit, extension and launcher registration."""

import os
import re
import shutil

from .configuration import EXT_UUID, EnsureConfiguration
from .files import read_text, run_process, write_text
from .report import Report, change, note, ok, problem
from .templates import launcher_text, units


def ensure_link(settings: EnsureConfiguration, rep: Report) -> None:
    """Ensure the command symlink."""
    link = settings.base.home / ".local" / "bin" / "pcctl"
    try:
        if os.path.realpath(link) == os.path.realpath(settings.base.bin) and os.access(str(settings.base.bin), os.X_OK):
            ok(rep, "command: ~/.local/bin/pcctl")
            return
    except OSError:
        pass
    change(rep, "command: ~/.local/bin/pcctl symlink")
    if rep.check:
        return
    link.parent.mkdir(parents=True, exist_ok=True)
    if not os.access(str(settings.base.bin), os.X_OK):  # an installation owned by root (an image) is executable already
        settings.base.bin.chmod(0o755)
    if link.exists() or link.is_symlink():
        link.unlink()
    link.symlink_to(settings.base.bin)


def ensure_systemd(settings: EnsureConfiguration, rep: Report) -> None:
    """Update the systemd unit files and enable them."""
    if not shutil.which("systemctl", path=settings.path):
        problem(rep, "systemd: systemctl not found; the daemon will be started on demand instead")
        return
    changed = False
    for name, body in units(settings).items():
        path = settings.systemd_dir / name
        if read_text(path) != body:
            changed = True
            change(rep, f"systemd: {name}")
            if not rep.check:
                write_text(path, body, 0o644)
    if rep.check:
        if not changed:
            ok(rep, "systemd: unit files")
        return
    if changed:
        run_process(["systemctl", "--user", "daemon-reload"])
    for unit in ("pcctld.service", "pcctl-ensure.path", "pcctl-ensure.timer"):
        code, unused_output = run_process(["systemctl", "--user", "is-enabled", unit])
        if code != 0:
            c2, out = run_process(["systemctl", "--user", "enable", unit])
            (change if c2 == 0 else problem)(rep, f"systemd: enable {unit}" + ("" if c2 == 0 else f": {out}"))
        code, unused_output = run_process(["systemctl", "--user", "is-active", unit])
        if code != 0:
            c2, out = run_process(["systemctl", "--user", "start", unit])
            (change if c2 == 0 else problem)(rep, f"systemd: start {unit}" + ("" if c2 == 0 else f": {out}"))
    if not changed:
        ok(rep, "systemd: daemon, watcher and timer enabled")


def ensure_extension(settings: EnsureConfiguration, rep: Report) -> None:
    """Check the GNOME Shell extension registration."""
    src = settings.base.root / "extension" / EXT_UUID
    if not (src / "extension.js").is_file():
        problem(rep, "extension: source missing in the checkout")
        return
    if not shutil.which("gnome-shell", path=settings.path):
        note(rep, "extension: GNOME Shell not found, skipped")
        return
    if os.path.realpath(settings.ext_dir) != os.path.realpath(src):
        change(rep, f"extension: linked {settings.ext_dir}")
        if not rep.check:
            settings.ext_dir.parent.mkdir(parents=True, exist_ok=True)
            if settings.ext_dir.is_symlink():
                settings.ext_dir.unlink()
            elif settings.ext_dir.exists():
                shutil.rmtree(settings.ext_dir)
            settings.ext_dir.symlink_to(src)
    code, out = run_process(["gsettings", "get", "org.gnome.shell", "enabled-extensions"])
    if code != 0:
        problem(rep, f"extension: cannot read enabled-extensions ({out})")
        return
    enabled = re.findall(r"'([^']*)'", out)
    if EXT_UUID not in enabled:
        change(rep, "extension: enabled (takes effect at the next login)")
        if not rep.check:
            value = "[" + ", ".join(f"'{e}'" for e in [*enabled, EXT_UUID]) + "]"
            run_process(["gsettings", "set", "org.gnome.shell", "enabled-extensions", value])
    code, out = run_process(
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
        current = re.search(r"^const VERSION = (\d+);", read_text(src / "extension.js") or "", re.M)
        if loaded and current and int(loaded.group(1)) < int(current.group(1)):
            note(
                rep,
                f"extension: the running shell still has version {loaded.group(1)}; version "
                f"{current.group(1)} (the band on the monitor in use only, not on all of them) loads at the next logout/login",
            )
        else:
            ok(rep, "extension: loaded in the running shell")
    else:
        note(
            rep,
            "extension: installed, becomes active after the next logout/login "
            "(until then `windows` is unavailable; everything else works)",
        )


def ensure_launcher(settings: EnsureConfiguration, rep: Report) -> None:
    """Update the panel application launcher."""
    if read_text(settings.launcher) == launcher_text(settings):
        ok(rep, 'panel: launcher "Agenti" in the applications menu')
        return
    change(rep, f"panel: launcher written to {settings.launcher}")
    if not rep.check:
        write_text(settings.launcher, launcher_text(settings), 0o644)
