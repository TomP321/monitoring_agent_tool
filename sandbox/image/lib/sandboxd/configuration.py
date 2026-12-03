"""Frozen configuration snapshots."""

from __future__ import annotations

import math
import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType


def numeric[T: (int, float)](env: Mapping[str, str], name: str, default: T, convert: type[T]) -> T:
    """Read a numeric setting, logging malformed values once."""
    raw = env.get(name)
    if not raw:
        return default
    try:
        value = convert(raw)
        if not math.isfinite(value):
            raise ValueError
        return value
    except (ValueError, OverflowError):
        print(f"configuration: {name} is invalid; using {default}", file=sys.stderr, flush=True)
        return default


@dataclass(frozen=True, slots=True)
class AccountsConfig:
    """Configuration of the accounts program."""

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
    def from_env(cls) -> AccountsConfig:
        """Read the program configuration from the environment."""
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
            "/usr/local/share/sandbox/AGENT_NOTES-headless.md"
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


@dataclass(frozen=True, slots=True)
class UsageConfig:
    """Configuration of the usage program."""

    home: Path
    out: Path
    interval: float
    top: int
    cg: Path
    tick: int
    page: int

    enabled: bool
    proc: Path = Path("/proc")

    @classmethod
    def from_env(cls) -> UsageConfig:
        """Read the program configuration from the environment."""
        env = dict(os.environ)
        home = Path("~").expanduser()
        out = home / ".local/state/sandbox/usage.jsonl"
        interval = max(1.0, numeric(env, "SANDBOX_USAGE_INTERVAL_S", 5.0, float))
        top = numeric(env, "SANDBOX_USAGE_TOP", 5, int)
        cg = Path("/sys/fs/cgroup")
        tick = os.sysconf("SC_CLK_TCK")
        page = os.sysconf("SC_PAGE_SIZE")
        return cls(
            home=home,
            out=out,
            interval=interval,
            top=top,
            cg=cg,
            tick=tick,
            page=page,
            enabled=(env.get("SANDBOX_USAGE") or "1").lower() not in ("0", "false", "no", "off"),
        )


@dataclass(frozen=True, slots=True)
class RecorderConfig:
    """Configuration of the recorder program."""

    home: Path
    dir: Path
    segment: int
    fps: int
    max_side: int
    format: str
    keep: float

    enabled: bool

    pcctl_root: str = "/opt/pcctl"

    @classmethod
    def from_env(cls) -> RecorderConfig:
        """Read the program configuration from the environment."""
        env = dict(os.environ)
        home = Path("~").expanduser()
        dir = home / "Videos/pcctl/watch"
        segment = max(30, numeric(env, "SANDBOX_WATCH_SEGMENT_S", 300, int))
        fps = numeric(env, "SANDBOX_WATCH_FPS", 12, int)
        max_side = numeric(env, "SANDBOX_WATCH_MAX_SIDE", 1280, int)
        format = (env.get("SANDBOX_WATCH_FORMAT") or "mp4").lower()
        keep = numeric(env, "SANDBOX_WATCH_KEEP_GB", 10.0, float) * 1e9
        return cls(
            home=home,
            dir=dir,
            segment=segment,
            fps=fps,
            max_side=max_side,
            format=format,
            keep=keep,
            enabled=(env.get("SANDBOX_WATCH") or "1").strip().lower() not in ("0", "false", "no", "off"),
            pcctl_root=env.get("PCCTL_ROOT") or "/opt/pcctl",
        )


@dataclass(frozen=True, slots=True)
class ExecTraceConfig:
    """Configuration of the exectrace program."""

    sock: str
    out: Path

    pcctl_root: str = "/opt/pcctl"

    @classmethod
    def from_env(cls) -> ExecTraceConfig:
        """Read the program configuration from the environment."""
        env = dict(os.environ)
        sock = env.get("SANDBOX_EXEC_SOCKET") or "/run/sandbox/exec.sock"
        out = Path("~").expanduser() / ".local/state/sandbox/exec.jsonl"
        return cls(sock=sock, out=out, pcctl_root=env.get("PCCTL_ROOT") or "/opt/pcctl")


@dataclass(frozen=True, slots=True)
class LimitsConfig:
    """Configuration of the limits program."""

    out: Path

    @classmethod
    def from_env(cls) -> LimitsConfig:
        """Read the program configuration from the environment."""
        out = Path("~").expanduser() / ".local/state/sandbox/limits.jsonl"
        return cls(out=out)
