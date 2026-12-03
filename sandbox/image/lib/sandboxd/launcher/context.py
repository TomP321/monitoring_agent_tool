"""Live process state."""

import threading
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from .configuration import Config
from .docker import DockerAPI, DockerClient


class WorkerState(StrEnum):
    """Worker state values."""

    STARTING = "starting"
    RUNNING = "running"
    STOPPING = "stopping"


@dataclass(init=False)
class Launcher:
    """Live launcher state."""

    config: Config
    docker: DockerAPI
    lock: threading.RLock
    running: dict[str, WorkerState]

    def __init__(self, config: Config, docker: DockerAPI | None = None) -> None:
        self.config = config
        self.docker = docker if docker is not None else DockerClient(config.docker)
        self.lock = threading.RLock()
        self.running: dict[str, WorkerState] = {}


def say(msg: str) -> None:
    """Write a service log message."""
    print(f"launcher: {msg}", flush=True)


def token(state: Launcher) -> str:
    """Read the launcher authorization token."""
    try:
        with Path(state.config.token_file).open(encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""
