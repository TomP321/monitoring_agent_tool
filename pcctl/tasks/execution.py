"""Create and run task turns."""

import os
import secrets
import shlex
import subprocess
import time
import uuid
from collections.abc import Iterable, Mapping
from pathlib import Path

from . import configuration
from .launcher import launcher
from .models import Task, TaskError, Turn, Wire
from .results import state
from .storage import load, process_start, save, store_files, task_dir

PREAMBLE = """\
[Task {id}, sent to this machine by a remote client{who}.]
Your working folder is {dir}. Files sent with this message are in {dir}/in/{inputs}.
Put every file you produce for the requester in {dir}/out/ (keep its name meaningful): the files there are
returned to them with your answer. Check your result before you finish. Your final message is what the
requester reads: say what you did, what is in out/, and anything that did not work.

Message:
"""


def command(meta: Wire, n: int, d: str) -> str:
    """The shell command of turn n: the agent reads the prompt from a file, its output goes next to it."""

    def p(name: str) -> str:
        return shlex.quote(str(Path(d) / f"turn-{n}.{name}"))

    model = ["--model", meta["model"]] if meta.get("model") else []
    if meta["agent"] == "claude":
        sess = ["--session-id", meta["session"]] if n == 1 else ["--resume", meta["session"]]
        # stream-json: besides the answer it carries Claude's rate_limit_event (5-hour and weekly windows)
        argv = ["claude", "-p", "--output-format", "stream-json", "--verbose", *sess, *model]
    else:
        model = ["-m", meta["model"]] if meta.get("model") else []
        if n == 1:
            argv = [
                "codex",
                "exec",
                "--skip-git-repo-check",
                "--json",
                "-o",
                str(Path(d) / f"turn-{n}.msg"),
                *model,
                "-",
            ]
        else:
            argv = [
                "codex",
                "exec",
                "resume",
                "--skip-git-repo-check",
                "--json",
                "-o",
                str(Path(d) / f"turn-{n}.msg"),
                *model,
                meta["session"],
                "-",
            ]
    run = " ".join(shlex.quote(a) for a in argv)
    return (
        f"cd {shlex.quote(d)} && {run} < {p('prompt')} > {p('out')} 2> {p('err')}; "
        f"echo $? > {p('exit')}.tmp && mv {p('exit')}.tmp {p('exit')}"
    )


def start_turn(
    d: str,
    meta: Wire,
    n: int,
    message: str,
    inputs: list[str],
    env: Mapping[str, str],
    who: str = "",
    *,
    settings: configuration.TaskConfiguration | None = None,
) -> subprocess.Popen[bytes] | None:
    """Write the turn prompt and start the configured agent."""
    settings = settings or configuration.read()
    listing = "" if not inputs else ":\n  " + "\n  ".join(inputs)
    prompt = (
        PREAMBLE.format(
            id=meta["id"],
            who=f" ({who})" if who else "",
            dir=d,
            inputs=listing if inputs else " (none with this message)",
        )
        + message
    )
    with (Path(d) / f"turn-{n}.prompt").open("w", encoding="utf-8") as f:
        f.write(prompt)
    if settings.launcher_url:  # a container of its own runs it (pcctl task-run, over there)
        answer = launcher("POST", "/turn", {"task": meta["id"], "turn": n}, settings=settings)
        meta["turns"].append(
            Turn(n, message[:2000], inputs, time.time(), worker=answer.get("container"), exec=answer.get("exec")).wire(
                remote=True
            )
        )
        save(d, meta)
        return None
    proc = subprocess.Popen(
        ["bash", "-c", command(meta, n, d)],
        cwd=d,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        env=env,
    )
    meta["turns"].append(
        Turn(n, message[:2000], inputs, time.time(), pid=proc.pid, pid_start=process_start(proc.pid)).wire(remote=False)
    )
    save(d, meta)
    from .. import taskview

    taskview.open_window(d, n, env)  # the work in a window of the desktop, for the screen recording
    return proc


def run_turn(d: str, n: int) -> int:
    """`pcctl task-run DIR N`, inside a task's own container: the turn in the foreground, shown in a window."""
    try:
        fd = os.open(Path(d) / f"turn-{n}.start.err", os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
        os.dup2(fd, 2)
    except OSError:
        pass
    try:
        meta = load(d)
        from .. import taskview

        taskview.open_window(d, n, dict(os.environ))
        return subprocess.run(["bash", "-c", command(meta, n, d)], cwd=d, stdin=subprocess.DEVNULL).returncode
    except Exception:
        import traceback

        traceback.print_exc()
        exit_file = Path(d) / f"turn-{n}.exit"
        if not exit_file.exists():
            with exit_file.open("w", encoding="utf-8") as f:
                f.write("70\n")
        return 70


def create(
    agent: str,
    message: object,
    files: Iterable[object] | None,
    model: str | None,
    env: Mapping[str, str],
    who: str = "",
    *,
    settings: configuration.TaskConfiguration | None = None,
) -> tuple[str, Wire, subprocess.Popen[bytes] | None]:
    """Create a task and start its first turn."""
    settings = settings or configuration.read()
    if agent not in ("claude", "codex"):
        raise TaskError("agent must be claude or codex")
    if not isinstance(message, str) or not message.strip():
        raise TaskError("a task needs a message")
    tid = time.strftime("t-%Y%m%d-%H%M%S-") + secrets.token_hex(2)
    d = str(settings.root / tid)
    (Path(d) / "in").mkdir(parents=True)
    (Path(d) / "out").mkdir(parents=True)
    meta = Task(tid, agent, model or None, time.time(), str(uuid.uuid4()) if agent == "claude" else None).wire()
    inputs = store_files(d, files)
    proc = start_turn(d, meta, 1, message, inputs, env, who, settings=settings)
    return d, meta, proc


def reply(
    tid: str | None,
    message: object,
    files: Iterable[object] | None,
    env: Mapping[str, str],
    who: str = "",
    *,
    settings: configuration.TaskConfiguration | None = None,
) -> tuple[str, Wire, subprocess.Popen[bytes] | None]:
    """Start a subsequent turn of a completed task."""
    settings = settings or configuration.read()
    d = task_dir(tid, settings=settings)
    meta = load(d)
    st = state(d, meta, settings=settings)
    if st["running"]:
        raise TaskError(f"{tid} is still working on message {st['turn']}: wait for it (action=result)")
    if not isinstance(message, str) or not message.strip():
        raise TaskError("reply needs a message")
    if not meta.get("session"):
        raise TaskError(f"{tid}: the agent's session is not known, it cannot be continued; start a new task")
    inputs = store_files(d, files)
    n = len(meta["turns"]) + 1
    proc = start_turn(d, meta, n, message, inputs, env, who, settings=settings)
    return d, meta, proc
