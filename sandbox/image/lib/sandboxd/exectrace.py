"""Collect program start records."""

from __future__ import annotations

import contextlib
import json
import os
import socket
import time
from collections.abc import Callable
from pathlib import Path

from .common import Document
from .configuration import ExecTraceConfig as Config
from .pcctl_api import redactor

MAX_BYTES, KEEP, ARG_LIMIT = 50_000_000, 3, 4000


def parse_datagram(datagram: bytes, me: int, redact: Callable[[str], str]) -> Document | None:
    """Parse a program start datagram into a record."""
    try:
        head, cwd, cmd = datagram.split(b"\n", 2)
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


def rotate(config: Config) -> None:
    """Rotate program start records."""
    for i in range(KEEP - 1, 0, -1):
        with contextlib.suppress(OSError):
            Path(f"{config.out}.{i}").replace(f"{config.out}.{i + 1}")
    config.out.replace(config.out.with_name(config.out.name + ".1"))


def serve(config: Config) -> None:
    """Run the service with the supplied state."""
    redact = redactor(config.pcctl_root)
    (config.out.parent).mkdir(exist_ok=True, parents=True)
    with contextlib.suppress(OSError):
        Path(config.sock).unlink()
    s = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 << 20)
    s.bind(config.sock)
    Path(config.sock).chmod(0o666)
    me = os.getpid()
    f = config.out.open("a", encoding="utf-8")
    print(f"recording every program start -> {config.out}", flush=True)
    while True:
        datagram = s.recv(8192)
        entry = parse_datagram(datagram, me, redact)
        if entry is None:
            continue
        try:
            if config.out.stat().st_ino != os.fstat(f.fileno()).st_ino:
                raise OSError
        except OSError:
            f.close()
            (config.out.parent).mkdir(exist_ok=True, parents=True)
            f = config.out.open("a", encoding="utf-8")
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        f.flush()
        if f.tell() > MAX_BYTES:
            f.close()
            rotate(config)
            f = config.out.open("a", encoding="utf-8")


def main() -> None:
    """Run the command."""
    serve(Config.from_env())
