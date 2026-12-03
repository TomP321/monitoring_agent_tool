"""Frozen installation settings."""

import os
from dataclasses import dataclass
from pathlib import Path

from .. import configuration as config

EXT_UUID = "pcctl@local"


@dataclass(frozen=True)
class EnsureConfiguration:
    """Paths and environment snapshot for one repair or removal."""

    base: config.Configuration
    path: str | None
    claude_json: Path
    claude_dir: Path
    claude_settings: Path
    claude_md: Path
    codex_dir: Path
    codex_toml: Path
    codex_hooks: Path
    codex_md: Path
    systemd_dir: Path
    ext_dir: Path
    launcher: Path


def load() -> EnsureConfiguration:
    """Resolve user directories once for an installation command."""
    base = config.load()
    home = base.home
    claude = home / ".claude"
    codex = Path(os.environ.get("CODEX_HOME") or (home / ".codex"))
    user_config = Path(os.environ.get("XDG_CONFIG_HOME") or (home / ".config"))
    user_data = Path(os.environ.get("XDG_DATA_HOME") or (home / ".local" / "share"))
    return EnsureConfiguration(
        base,
        os.environ.get("PATH"),
        home / ".claude.json",
        claude,
        claude / "settings.json",
        claude / "CLAUDE.md",
        codex,
        codex / "config.toml",
        codex / "hooks.json",
        codex / "AGENTS.md",
        user_config / "systemd" / "user",
        user_data / "gnome-shell" / "extensions" / EXT_UUID,
        user_data / "applications" / "local.pcctl.Panel.desktop",
    )
