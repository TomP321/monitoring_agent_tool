"""Installation orchestration, backups and repair report."""

import contextlib
import json
import os
import shutil
import time
from pathlib import Path

from .claude import ensure_claude
from .codex import ensure_codex
from .configuration import EnsureConfiguration, load
from .files import read_text, write_text
from .local import ensure_extension, ensure_launcher, ensure_link, ensure_systemd
from .report import Report, problem


def throttled(settings: EnsureConfiguration) -> tuple[bool, Path, list[float]]:
    """Guard against a write war with an agent that keeps rewriting its config: max 8 repairs per 10 min."""
    path = settings.base.state_dir / "ensure-writes.json"
    now = time.time()
    try:
        stamps = [t for t in json.loads(read_text(path) or "[]") if now - t < 600]
    except ValueError:
        stamps = []
    if len(stamps) >= 8:
        return True, path, stamps
    return False, path, stamps


def backup_originals(settings: EnsureConfiguration) -> None:
    """Once, before the first change: keep a copy of the agent files this tool edits in place."""
    dest = settings.base.state_dir / "original-configs"
    if (dest).is_dir():
        return
    dest.mkdir(parents=True, mode=0o700)
    for path in (
        settings.claude_settings,
        settings.claude_md,
        settings.codex_toml,
        settings.codex_hooks,
        settings.codex_md,
    ):
        if (path).is_file():
            name = os.path.relpath(path, settings.base.home).replace(os.sep, "__")
            shutil.copy2(path, dest / name)


def run(settings: EnsureConfiguration, *, quiet: bool = False, check: bool = False) -> Report:
    """Execute the repair steps independently."""
    rep = Report(quiet=quiet, check=check)
    is_throttled, stamp_path, stamps = throttled(settings)
    if is_throttled and not check and quiet:
        return rep
    if not check:
        settings.base.state_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
        backup_originals(settings)
    for step in (ensure_link, ensure_systemd, ensure_claude, ensure_codex, ensure_extension, ensure_launcher):
        try:
            step(settings, rep)
        except Exception as e:  # one broken step must not prevent the others
            problem(rep, f"{step.__name__}: {type(e).__name__}: {e}")
    if rep.changed and not check:
        stamps.append(time.time())
        with contextlib.suppress(OSError):
            write_text(stamp_path, json.dumps(stamps), 0o600)
    return rep


def main(*, quiet: bool = False, check: bool = False) -> int:
    """Run ensure and print its historical report."""
    rep = run(load(), quiet=quiet, check=check)
    if not quiet or rep.problems:
        for kind, what in rep.lines:
            if quiet and kind in ("ok", "note"):
                continue
            print(f"[{kind}] {what}")
    if quiet and rep.changed:
        print("pcctl ensure: " + "; ".join(rep.changed))
    return 1 if rep.problems else 0
