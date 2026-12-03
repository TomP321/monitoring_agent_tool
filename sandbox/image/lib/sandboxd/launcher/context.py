"""State private to one launcher process; configuration is a snapshot of the environment."""

import threading
from enum import StrEnum

from .config import Config
from .docker import DockerAPI, DockerClient


class WorkerState(StrEnum):
    STARTING = "starting"
    RUNNING = "running"
    STOPPING = "stopping"


class Context:
    def __init__(self, config: Config, docker: DockerAPI | None = None) -> None:
        self.config = config
        self.docker = docker if docker is not None else DockerClient(config.docker)
        self.lock = threading.RLock()
        self.running: dict[str, WorkerState] = {}


def say(msg: str) -> None:
    print(f"launcher: {msg}", flush=True)
