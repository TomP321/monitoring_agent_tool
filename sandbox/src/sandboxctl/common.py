"""Shared I/O primitives."""

from __future__ import annotations

import getpass
import os
import re
import subprocess
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import NoReturn


def out(msg: str = "") -> None:
    """Print a line to standard output."""
    print(msg, flush=True)


class CliError(Exception):
    """A reported command failure."""

    def __init__(self, message: str, code: int = 1) -> None:
        super().__init__(message)
        self.code = code


def die(msg: str, code: int = 1) -> NoReturn:
    """Raise a reported command failure."""
    raise CliError(msg, code)


def run(
    cmd: Sequence[str], *, cwd: Path | None = None, timeout: float | None = None
) -> subprocess.CompletedProcess[str]:
    """Run a command and capture its output."""
    return subprocess.run(cmd, capture_output=True, text=True, stdin=subprocess.DEVNULL, cwd=cwd, timeout=timeout)


def interactive() -> bool:
    """Check whether standard input is interactive."""
    return sys.stdin.isatty() and sys.stdout.isatty()


def ask(question: str, options: Sequence[str], default: int = 1) -> int:
    """Ask for a numbered choice.

    Returns:
        Zero-based index of the selected option.
    """
    out(question)
    for i, o in enumerate(options, 1):
        out(f"  {i}) {o}")
    while True:
        try:
            a = input(f"choice [{default}]: ").strip() or str(default)
        except EOFError:
            die("cancelled")
        if a.isdigit() and 1 <= int(a) <= len(options):
            return int(a) - 1


def ask_text(
    question: str, default: str | None = None, check: str | None = None, *, secret: bool = False, optional: bool = False
) -> str:
    """Read and validate a text response."""
    while True:
        try:
            prompt = f"{question}{f' [{default}]' if default else ''}: "
            a = (getpass.getpass(prompt) if secret else input(prompt)).strip() or (default or "")
        except EOFError:
            die("cancelled")
        if not a and optional:
            return ""
        if a and (not check or re.fullmatch(check, a)):
            return a
        out("  that does not look right, try again" if a else "  an answer is needed")


def write_file(path: Path, text: str, mode: int = 0o644) -> None:
    """Write a file with the specified mode."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    (path).chmod(mode)


def edit_lines(path: Path, values: Mapping[str, str], mode: int) -> None:
    """Edit key-value lines while preserving their order."""
    try:
        with path.open(encoding="utf-8") as f:
            lines = f.read().splitlines()
    except FileNotFoundError:
        lines = []
    left = dict(values)
    for i, line in enumerate(lines):
        k = line.split("=", 1)[0].strip()
        if "=" in line and not line.lstrip().startswith("#") and k in left:
            lines[i] = f"{k}={left.pop(k)}"
    lines += [f"{k}={v}" for k, v in left.items()]
    write_file(path, "\n".join(lines) + "\n", mode)
