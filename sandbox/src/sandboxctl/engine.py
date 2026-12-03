"""Container engine invocation."""

from __future__ import annotations

import re
import shlex
import shutil
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, overload

from .common import CliError, run
from .configuration import Configuration


def docker(configuration: Configuration) -> list[str]:
    """Discover the container engine command."""
    env = configuration.environ.get("SANDBOX_DOCKER")
    if env:
        return shlex.split(env)
    for name in ("docker", "podman"):
        if shutil.which(name):
            return [name]
    raise CliError(
        "no container engine found: install Docker (or Podman), or set SANDBOX_DOCKER, e.g. "
        "SANDBOX_DOCKER='sudo docker'"
    )


@dataclass(frozen=True)
class Engine:
    """Container engine command prefix."""

    prefix: tuple[str, ...]


def discover_engine(configuration: Configuration) -> Engine:
    """Create the container engine command value."""
    return Engine(tuple(docker(configuration)))


def engine_command(state: Engine, *args: str) -> list[str]:
    """Build a complete engine command."""
    return [*state.prefix, *args]


def engine_capture(
    state: Engine, *args: str, cwd: Path | None = None, timeout: float | None = None
) -> subprocess.CompletedProcess[str]:
    """Execute an engine command and capture its output."""
    return run(engine_command(state, *args), cwd=cwd, timeout=timeout)


def engine_call(state: Engine, *args: str, cwd: Path | None = None, env: Mapping[str, str] | None = None) -> int:
    """Execute an engine command with inherited streams."""
    return subprocess.call(engine_command(state, *args), cwd=cwd, env=env)


@overload
def compose(configuration: Configuration, d: Path, *args: str, interactive_io: Literal[True]) -> int: ...


@overload
def compose(
    configuration: Configuration, d: Path, *args: str, interactive_io: Literal[False] = False
) -> subprocess.CompletedProcess[str]: ...


def compose(
    configuration: Configuration, d: Path, *args: str, interactive_io: bool = False
) -> int | subprocess.CompletedProcess[str]:
    """Invoke Docker Compose in a deployment directory."""
    engine = discover_engine(configuration)
    if interactive_io:
        return engine_call(engine, "compose", *args, cwd=d)
    return engine_capture(engine, "compose", *args, cwd=d)


def project_dir(configuration: Configuration, name: str) -> Path | None:
    """Find the directory of a running Compose project."""
    if not configuration.environ.get("SANDBOX_DOCKER") and not (shutil.which("docker") or shutil.which("podman")):
        return None
    try:
        r = engine_capture(
            discover_engine(configuration),
            "ps",
            "-a",
            "--filter",
            f"label=com.docker.compose.project={name}",
            "--format",
            '{{.Label "com.docker.compose.project.working_dir"}}',
            timeout=20,
        )
    except (OSError, subprocess.SubprocessError, CliError):
        return None
    dirs = {line.strip() for line in r.stdout.splitlines() if line.strip()} if r.returncode == 0 else set()
    return Path(sorted(dirs)[0]) if dirs else None


def gpu_mode(configuration: Configuration) -> str | None:
    """Detect the engine graphics card integration."""
    engine_report = engine_capture(discover_engine(configuration), "info").stdout
    if "nvidia.com/gpu=all" in engine_report:
        return "cdi"
    return "nvidia" if re.search(r"^\s*Runtimes:.*\bnvidia\b", engine_report, re.M) else None


def worker_limits(configuration: Configuration) -> dict[str, str]:
    """Calculate worker resource defaults for the host."""
    try:
        gb = (
            int(engine_capture(discover_engine(configuration), "info", "--format", "{{.MemTotal}}").stdout.strip())
            / 2**30
        )
    except (ValueError, OSError, CliError):
        return {}
    if gb >= 24:
        return {}
    mem = max(2, min(8, int(gb // 2)))
    n = str(max(1, min(6, int(gb // mem) + 1)))
    return {"SANDBOX_WORKER_MEMORY": f"{mem}g", "SANDBOX_MAX_WORKERS": n, "SANDBOX_MAX_SESSIONS": n}
