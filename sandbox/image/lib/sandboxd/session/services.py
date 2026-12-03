import contextlib
import os
import signal
import subprocess
import threading
import time
from collections.abc import Callable
from enum import StrEnum
from pathlib import Path
from typing import BinaryIO

from .context import Context


class Service:
    """One long-running program: started, its output copied to the container log and to a file, restarted
    when it dies (with a growing pause, so a program that cannot start does not spin)."""

    def __init__(
        self,
        context: Context,
        name: str,
        argv: list[str],
        ready: Callable[[], bool] | None = None,
        ready_timeout: float = 60,
        vital: bool = False,
        after_start: Callable[[], None] | None = None,
        env: dict[str, str] | None = None,
        on_line: Callable[[str], None] | None = None,
    ) -> None:
        self.context = context
        self.name, self.argv, self.ready, self.ready_timeout = name, argv, ready, ready_timeout
        self.vital = vital  # without it nothing else can work: the session ends with it
        self.after_start = after_start
        self.on_line = on_line  # called with every line the program prints
        self.env = env or {}
        self.proc: subprocess.Popen[bytes] | None = None
        self.starts = 0
        self.last_start = 0.0
        self.pause = 1.0

    def start(self) -> bool:
        self.starts += 1
        self.last_start = time.monotonic()
        logf = (Path(self.context.config.log_dir) / (self.name + ".log")).open("ab")
        logf.write(
            f"\n--- start {self.starts} at {time.strftime('%Y-%m-%d %H:%M:%S')}: {' '.join(self.argv)}\n".encode()
        )
        logf.flush()
        try:
            self.proc = subprocess.Popen(
                self.argv,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                env={**os.environ, **self.env},
                start_new_session=True,
                cwd=self.context.config.home,
            )
        except OSError as e:
            self.context.say(f"cannot start: {e}", self.name)
            logf.close()
            self.proc = None
            return False
        threading.Thread(target=self._pump, args=(self.proc, logf), daemon=True).start()
        proc, ready = self.proc, self.ready
        if ready and not self.context.wait_for(lambda: proc.poll() is not None or ready(), self.ready_timeout):
            self.context.say(f"not ready after {self.ready_timeout} s, going on anyway", self.name)
        if self.proc.poll() is not None:
            self.context.say(f"exited at once with status {self.proc.returncode}", self.name)
            return False
        self.context.say(f"up (pid {self.proc.pid})", self.name)
        if self.after_start:
            try:
                self.after_start()
            except Exception as e:  # a convenience step must never take the session down
                self.context.say(f"after-start step failed: {e!r}", self.name)
        return True

    def _pump(self, proc: subprocess.Popen[bytes], logf: BinaryIO) -> None:
        with logf:
            assert proc.stdout is not None  # always PIPE
            for raw in proc.stdout:
                logf.write(raw)
                logf.flush()
                line = raw.decode("utf-8", "replace").rstrip()
                self.context.say(line, self.name)
                if self.on_line:
                    with contextlib.suppress(Exception):
                        self.on_line(line)

    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def stop(self, grace: float = 8) -> None:
        if self.proc is None or self.proc.poll() is not None:
            return
        with contextlib.suppress(OSError):
            os.killpg(self.proc.pid, signal.SIGTERM)
        try:
            self.proc.wait(grace)
        except subprocess.TimeoutExpired:
            with contextlib.suppress(OSError):
                os.killpg(self.proc.pid, signal.SIGKILL)
            self.proc.wait(5)


class RestartAction(StrEnum):
    KEEP = "keep"
    RESET = "reset"
    WAIT = "wait"
    EXIT = "exit"
    RESTART = "restart"


def restart_action(*, alive: bool, vital: bool, elapsed: float, pause: float) -> RestartAction:
    if alive:
        return RestartAction.RESET if elapsed > 60 else RestartAction.KEEP
    if vital:
        return RestartAction.EXIT
    if elapsed < pause:
        return RestartAction.WAIT
    return RestartAction.RESTART
