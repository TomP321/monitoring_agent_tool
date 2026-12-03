"""Immutable task runner settings."""

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class TaskConfiguration:
    """Task folder, limit observations and launcher connection."""

    home: Path
    root: Path
    limits: Path
    launcher_url: str
    launcher_token_file: str


def read() -> TaskConfiguration:
    """Capture task settings from the invoking environment."""
    home = Path.home()
    return TaskConfiguration(
        home,
        home / "work" / "tasks",
        home / ".local/state/sandbox/limits.jsonl",
        os.environ.get("PCCTL_TASK_LAUNCHER") or "",
        os.environ.get("PCCTL_TASK_LAUNCHER_TOKEN_FILE") or "",
    )
