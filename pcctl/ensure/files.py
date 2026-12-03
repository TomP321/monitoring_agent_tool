"""Atomic file operations and local command execution."""

import contextlib
import os
import shutil
from collections.abc import Mapping
from pathlib import Path

from .configuration import EnsureConfiguration


def read_text(path: Path) -> str | None:
    """Read a text file, or None when absent."""
    try:
        with path.open(encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        return None


def write_text(path: Path, text: str, mode: int | None = None) -> None:
    """Atomic replace that keeps the original file mode (these files may hold credentials-adjacent data)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if mode is None:
        try:
            mode = path.stat().st_mode & 0o777
        except FileNotFoundError:
            mode = 0o644
    staging = Path(f"{path}.pcctl-tmp-{os.getpid()}")
    fd = os.open(staging, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        staging.chmod(mode)
        staging.replace(path)
    except BaseException:
        with contextlib.suppress(OSError):
            staging.unlink()
        raise


def which(settings: EnsureConfiguration, name: str) -> str | None:
    """Find an executable using the historical search path."""
    path = os.pathsep.join(
        [
            settings.path or "",
            str(settings.base.home / ".local" / "bin"),
            str(settings.base.home / ".claude" / "local"),
            str(settings.base.home / ".npm-global" / "bin"),
            "/usr/local/bin",
            "/opt/homebrew/bin",
        ]
    )
    return shutil.which(name, path=path)


def run_process(cmd: list[str], timeout: int = 40, env: Mapping[str, str] | None = None) -> tuple[int, str]:
    """Run a local registration command and capture its output."""
    import subprocess

    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL, env=env)
        return r.returncode, (r.stdout + r.stderr).strip()
    except (OSError, subprocess.SubprocessError) as e:
        return 127, str(e)
