"""Writes down every program started in the sandbox: one JSON line each in ~/.local/state/sandbox/exec.jsonl.

The agents' hooks report what the agents ask for (a command, an edit); this is the layer underneath: what
actually ran, whoever started it, including what a script or a build spawned. The lines come from a small
library loaded into every dynamically linked program (sandbox/image/src/exectrace.c). Statically linked
programs do not announce themselves; what they start does.
"""

from __future__ import annotations

import contextlib
import json
import os
import socket
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .common import Document
from .pcctl_api import redactor


@dataclass(frozen=True, slots=True)
class Config:
    sock: str
    out: Path

    pcctl_root: str = "/opt/pcctl"

    @classmethod
    def from_env(cls) -> Config:
        env = dict(os.environ)
        sock = env.get("SANDBOX_EXEC_SOCKET") or "/run/sandbox/exec.sock"
        out = Path("~").expanduser() / ".local/state/sandbox/exec.jsonl"
        return cls(sock=sock, out=out, pcctl_root=env.get("PCCTL_ROOT") or "/opt/pcctl")


MAX_BYTES, KEEP, ARG_LIMIT = 50_000_000, 3, 4000


def parse_datagram(data: bytes, me: int, redact: Callable[[str], str]) -> Document | None:
    try:
        head, cwd, cmd = data.split(b"\n", 2)
        pid, ppid, uid = (int(x) for x in head.split())
    except ValueError:
        return None  # malformed or truncated datagrams are routine
    if pid == me:
        return None
    argv = [a.decode("utf-8", "replace") for a in cmd.split(b"\0") if a]
    line = redact(" ".join(argv))
    entry: Document = {
        "t": round(time.time(), 3),
        "pid": pid,
        "ppid": ppid,
        "uid": uid,
        "cwd": cwd.decode("utf-8", "replace"),
        "cmd": line[:ARG_LIMIT],
    }
    if len(line) > ARG_LIMIT:
        entry["chars"] = len(line)
    return entry


class ExecTrace:
    def __init__(self, config: Config) -> None:
        self.config = config

    def rotate(self) -> None:
        for i in range(KEEP - 1, 0, -1):
            with contextlib.suppress(OSError):
                Path(f"{self.config.out}.{i}").replace(f"{self.config.out}.{i + 1}")
        self.config.out.replace(self.config.out.with_name(self.config.out.name + ".1"))

    def main(self) -> None:
        redact = redactor(self.config.pcctl_root)
        (self.config.out.parent).mkdir(exist_ok=True, parents=True)
        with contextlib.suppress(OSError):
            Path(self.config.sock).unlink()
        s = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 << 20)
        s.bind(self.config.sock)
        Path(self.config.sock).chmod(0o666)  # programs of any user, root included, report here
        me = os.getpid()
        f = self.config.out.open("a", encoding="utf-8")  # kept open until rotated or replaced
        print(f"recording every program start -> {self.config.out}", flush=True)
        while True:
            data = s.recv(8192)
            entry = parse_datagram(data, me, redact)
            if entry is None:
                continue
            try:  # the file was removed or replaced: start a new one
                if self.config.out.stat().st_ino != os.fstat(f.fileno()).st_ino:
                    raise OSError
            except OSError:
                f.close()
                (self.config.out.parent).mkdir(exist_ok=True, parents=True)
                f = self.config.out.open("a", encoding="utf-8")
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
            f.flush()
            if f.tell() > MAX_BYTES:
                f.close()
                self.rotate()
                f = self.config.out.open("a", encoding="utf-8")


def main() -> None:
    ExecTrace(Config.from_env()).main()
