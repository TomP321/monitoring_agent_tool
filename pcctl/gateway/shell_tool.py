"""Remote shell tool dispatch."""

import contextlib
import os
import secrets
import signal
import subprocess
import threading
import time
from pathlib import Path

from ..mcp.models import ToolError, Wire
from .models import ToolSession
from .paths import clip_output, resolve, session_env


def tool_shell(session: ToolSession, a: Wire) -> list[Wire]:
    """Execute the existing shell tool request."""
    command = a.get("command")
    if not isinstance(command, str) or not command.strip():
        raise ToolError("shell needs a command")
    cwd = resolve(a["cwd"], home=str(session.settings.home)) if a.get("cwd") else str(session.settings.home)
    if not Path(cwd).is_dir():
        raise ToolError(f"no such directory: {cwd}")
    from ..activity import clip, redact

    detail: Wire = {"chars": len(command), "cmd": clip(redact(command))}
    argv = ["bash", "-c", command]
    if a.get("background"):
        session.settings.jobs_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        job = time.strftime("%H%M%S") + "-" + secrets.token_hex(2)
        log_path = str(session.settings.jobs_dir / (job + ".log"))
        with Path(log_path).open("ab") as logf:
            proc = subprocess.Popen(
                argv,
                cwd=cwd,
                stdin=subprocess.DEVNULL,
                stdout=logf,
                stderr=logf,
                start_new_session=True,
                env=session_env(),
            )
        threading.Thread(target=proc.wait, daemon=True).start()  # do not leave a zombie behind
        session.report("shell", {**detail, "bg": True}, cwd=cwd)
        time.sleep(0.4)
        early = proc.poll()
        text = f"Started in the background: job {job}, pid {proc.pid}, output -> {log_path}\n" + (
            f"It has already ended with exit code {early}."
            if early is not None
            else f"Follow it with `tail -n 40 {log_path}`; stop it with `kill {proc.pid}`."
        )
        return [{"type": "text", "text": text}]
    timeout = max(1.0, min(float(a.get("timeout_s") or 120), 1800.0))
    t0 = time.monotonic()
    proc = subprocess.Popen(
        argv,
        cwd=cwd,
        stdin=subprocess.PIPE if a.get("stdin") is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        start_new_session=True,
        env=session_env(),
    )
    timed_out = False
    try:
        out, unused_stderr = proc.communicate(
            (a.get("stdin") or "").encode() if a.get("stdin") is not None else None, timeout=timeout
        )
    except subprocess.TimeoutExpired:
        timed_out = True
        with contextlib.suppress(OSError):
            os.killpg(proc.pid, signal.SIGKILL)
        out, unused_stderr = proc.communicate()
    ms = (time.monotonic() - t0) * 1000
    text = clip_output(out.decode("utf-8", "replace"))
    code = proc.returncode
    detail["exit"] = code
    if timed_out:
        detail["interrupted"] = True
    session.report(
        "shell",
        detail,
        ms=ms,
        cwd=cwd,
        err=(
            f"timed out after {timeout:g} s"
            if timed_out
            else (text.strip().splitlines() or [f"exit {code}"])[-1]
            if code
            else None
        ),
    )
    head = (
        f"Timed out after {timeout:g} s and was killed (use background:true for long commands)."
        if timed_out
        else f"exit code {code}"
    ) + f" · {ms / 1000:.1f} s"
    return [{"type": "text", "text": head + ("\n" + text if text else "\n(no output)")}]
