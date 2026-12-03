"""Service process state and supervision primitives."""

import contextlib
import os
import signal
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import BinaryIO

from .context import Session, say, wait_for


@dataclass(init=False)
class Service:
    """State of a supervised child process."""

    context: Session
    name: str
    argv: list[str]
    ready: Callable[[], bool] | None
    ready_timeout: float
    vital: bool
    after_start: Callable[[], None] | None
    on_line: Callable[[str], None] | None
    env: dict[str, str]
    proc: subprocess.Popen[bytes] | None
    starts: int
    last_start: float
    pause: float

    def __init__(
        self,
        context: Session,
        name: str,
        argv: list[str],
        ready: Callable[[], bool] | None = None,
        ready_timeout: float = 60,
        *,
        vital: bool = False,
        after_start: Callable[[], None] | None = None,
        env: dict[str, str] | None = None,
        on_line: Callable[[str], None] | None = None,
    ) -> None:
        self.context = context
        self.name, self.argv, self.ready, self.ready_timeout = name, argv, ready, ready_timeout
        self.vital = vital
        self.after_start = after_start
        self.on_line = on_line
        self.env = env or {}
        self.proc: subprocess.Popen[bytes] | None = None
        self.starts = 0
        self.last_start = 0.0
        self.pause = 1.0


def start_service(state: Service) -> bool:
    """Start a child process and wait for readiness."""
    state.starts += 1
    state.last_start = time.monotonic()
    logf = (Path(state.context.config.log_dir) / (state.name + ".log")).open("ab")
    logf.write(f"\n--- start {state.starts} at {time.strftime('%Y-%m-%d %H:%M:%S')}: {' '.join(state.argv)}\n".encode())
    logf.flush()
    try:
        state.proc = subprocess.Popen(
            state.argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env={**os.environ, **state.env},
            start_new_session=True,
            cwd=state.context.config.home,
        )
    except OSError as e:
        say(state.context, f"cannot start: {e}", state.name)
        logf.close()
        state.proc = None
        return False
    threading.Thread(target=pump_service, args=(state, state.proc, logf), daemon=True).start()
    proc, ready = state.proc, state.ready
    if ready and not wait_for(state.context, lambda: proc.poll() is not None or ready(), state.ready_timeout):
        say(state.context, f"not ready after {state.ready_timeout} s, going on anyway", state.name)
    if state.proc.poll() is not None:
        say(state.context, f"exited at once with status {state.proc.returncode}", state.name)
        return False
    say(state.context, f"up (pid {state.proc.pid})", state.name)
    if state.after_start:
        try:
            state.after_start()
        except Exception as e:  # a convenience step must never take the session down
            say(state.context, f"after-start step failed: {e!r}", state.name)
    return True


def pump_service(state: Service, proc: subprocess.Popen[bytes], logf: BinaryIO) -> None:
    """Copy child output to the service log."""
    with logf:
        assert proc.stdout is not None
        for raw in proc.stdout:
            logf.write(raw)
            logf.flush()
            line = raw.decode("utf-8", "replace").rstrip()
            say(state.context, line, state.name)
            if state.on_line:
                with contextlib.suppress(Exception):
                    state.on_line(line)


def service_alive(state: Service) -> bool:
    """Check whether the child process is running."""
    return state.proc is not None and state.proc.poll() is None


def stop_service(state: Service, grace: float = 8) -> None:
    """Stop the child process group."""
    if state.proc is None or state.proc.poll() is not None:
        return
    with contextlib.suppress(OSError):
        os.killpg(state.proc.pid, signal.SIGTERM)
    try:
        state.proc.wait(grace)
    except subprocess.TimeoutExpired:
        with contextlib.suppress(OSError):
            os.killpg(state.proc.pid, signal.SIGKILL)
        state.proc.wait(5)


class RestartAction(StrEnum):
    """Restart action values."""

    KEEP = "keep"
    RESET = "reset"
    WAIT = "wait"
    EXIT = "exit"
    RESTART = "restart"


def restart_action(*, alive: bool, vital: bool, elapsed: float, pause: float) -> RestartAction:
    """Determine whether a service should restart."""
    if alive:
        return RestartAction.RESET if elapsed > 60 else RestartAction.KEEP
    if vital:
        return RestartAction.EXIT
    if elapsed < pause:
        return RestartAction.WAIT
    return RestartAction.RESTART
