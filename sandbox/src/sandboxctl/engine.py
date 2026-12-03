from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, overload

from .common import CliError, run


def docker() -> list[str]:
    """The container engine command: $SANDBOX_DOCKER, else docker, else podman."""
    env = os.environ.get("SANDBOX_DOCKER")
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
    prefix: tuple[str, ...]

    @classmethod
    def discover(cls) -> Engine:
        return cls(tuple(docker()))

    def command(self, *args: str) -> list[str]:
        return [*self.prefix, *args]

    def capture(
        self, *args: str, cwd: Path | None = None, timeout: float | None = None
    ) -> subprocess.CompletedProcess[str]:
        return run(self.command(*args), cwd=cwd, timeout=timeout)

    def call(self, *args: str, cwd: Path | None = None, env: Mapping[str, str] | None = None) -> int:
        return subprocess.call(self.command(*args), cwd=cwd, env=env)


@overload
def compose(d: Path, *args: str, interactive_io: Literal[True]) -> int: ...
@overload
def compose(d: Path, *args: str, interactive_io: Literal[False] = False) -> subprocess.CompletedProcess[str]: ...
def compose(d: Path, *args: str, interactive_io: bool = False) -> int | subprocess.CompletedProcess[str]:
    engine = Engine.discover()
    if interactive_io:
        return engine.call("compose", *args, cwd=d)
    return engine.capture("compose", *args, cwd=d)


def project_dir(name: str) -> Path | None:
    """The folder of the Docker Compose project of that name on this host, if it has containers; None when it
    has none or Docker cannot be asked."""
    if not os.environ.get("SANDBOX_DOCKER") and not (shutil.which("docker") or shutil.which("podman")):
        return None
    try:
        r = Engine.discover().capture(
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


def gpu_mode() -> str | None:
    """How Docker gives containers the NVIDIA card on this host: "cdi", "nvidia" (the NVIDIA runtime), or None."""
    info = Engine.discover().capture("info").stdout
    if "nvidia.com/gpu=all" in info:
        return "cdi"
    return "nvidia" if re.search(r"^\s*Runtimes:.*\bnvidia\b", info, re.M) else None


def worker_limits() -> dict[str, str]:
    """On a small machine (a VPS, Docker Desktop with a few GB) the containers of tasks and sessions get half
    of Docker's memory each, and as many run at once as fit, plus one. From 24 GB up: the defaults (8g, 6)."""
    try:
        gb = int(Engine.discover().capture("info", "--format", "{{.MemTotal}}").stdout.strip()) / 2**30
    except (ValueError, OSError, CliError):  # no engine here: the directory may be prepared for another host
        return {}
    if gb >= 24:
        return {}
    mem = max(2, min(8, int(gb // 2)))
    n = str(max(1, min(6, int(gb // mem) + 1)))
    return {"SANDBOX_WORKER_MEMORY": f"{mem}g", "SANDBOX_MAX_WORKERS": n, "SANDBOX_MAX_SESSIONS": n}
