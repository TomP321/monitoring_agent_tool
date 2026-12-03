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
    print(msg, flush=True)


class CliError(Exception):
    def __init__(self, message: str, code: int = 1) -> None:
        super().__init__(message)
        self.code = code


def die(msg: str, code: int = 1) -> NoReturn:
    raise CliError(msg, code)


def run(
    cmd: Sequence[str], *, cwd: Path | None = None, timeout: float | None = None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, capture_output=True, text=True, stdin=subprocess.DEVNULL, cwd=cwd, timeout=timeout)


def interactive() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty()


def ask(question: str, options: Sequence[str], default: int = 1) -> int:
    """A numbered choice; returns the index (0-based)."""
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
    question: str, default: str | None = None, check: str | None = None, secret: bool = False, optional: bool = False
) -> str:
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


def _write(path: Path, text: str, mode: int = 0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    (path).chmod(mode)


def _edit_lines(path: Path, values: Mapping[str, str], mode: int) -> None:
    """Set KEY=VALUE in a KEY=VALUE file, keeping comments and order; new keys go at the end."""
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
    _write(path, "\n".join(lines) + "\n", mode)
