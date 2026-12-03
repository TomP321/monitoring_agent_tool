"""Configuration of the account attachment program."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType


@dataclass(frozen=True, slots=True)
class Config:
    home: Path
    claude_json: Path
    claude_dir: Path
    claude_settings: Path
    codex_dir: Path
    codex_auth: Path
    codex_toml: Path
    codex_bin: str
    work: Path
    notes: Path
    claude_model: str
    codex_model: str
    claude_effort: str
    codex_effort: str

    autonomous: bool
    env_out: str | None
    secrets: Mapping[str, str | None]
    secrets_dir: Path = Path("/run/secrets")

    @classmethod
    def from_env(cls) -> Config:
        env = dict(os.environ)
        home = Path("~").expanduser()
        claude_json = home / ".claude.json"
        claude_dir = home / ".claude"
        claude_settings = claude_dir / "settings.json"
        codex_dir = home / ".codex"
        codex_auth = codex_dir / "auth.json"
        codex_toml = codex_dir / "config.toml"
        codex_bin = "/opt/codex/codex" if Path("/opt/codex/codex").exists() else "codex"
        work = home / "work"
        notes = env.get("SANDBOX_NOTES") or (
            "/usr/local/share/sandbox/AGENT_NOTES-headless.md"  # an image without a desktop
            if (env.get("SANDBOX_DESKTOP") or "1").strip().lower() in ("0", "false", "no", "off")
            else "/usr/local/share/sandbox/AGENT_NOTES.md"
        )
        claude_model = env.get("SANDBOX_CLAUDE_MODEL", "claude-opus-5-5").strip()
        codex_model = env.get("SANDBOX_CODEX_MODEL", "gpt-6.2-sol").strip()
        claude_effort = (env.get("SANDBOX_CLAUDE_EFFORT") or "").strip()
        codex_effort = (env.get("SANDBOX_CODEX_EFFORT") or "").strip()
        return cls(
            home=home,
            claude_json=claude_json,
            claude_dir=claude_dir,
            claude_settings=claude_settings,
            codex_dir=codex_dir,
            codex_auth=codex_auth,
            codex_toml=codex_toml,
            codex_bin=codex_bin,
            work=work,
            notes=Path(notes),
            claude_model=claude_model,
            codex_model=codex_model,
            claude_effort=claude_effort,
            codex_effort=codex_effort,
            autonomous=(env.get("SANDBOX_AUTONOMOUS") or "").strip().lower() in ("1", "true", "yes", "on"),
            env_out=env.get("SANDBOX_ENV_OUT"),
            secrets=MappingProxyType(
                {
                    k: (env.get(k) or "").strip() or None
                    for k in ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "CODEX_AUTH_JSON")
                }
            ),
        )
