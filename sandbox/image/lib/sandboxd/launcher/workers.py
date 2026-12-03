"""Worker lifecycle and task state."""

import json
import re
import secrets as secrets_mod
import threading
import time
from functools import partial
from pathlib import Path
from typing import cast

from ..common import Document, atomic_json
from ..records import SessionRecord, TaskState
from .containers import (
    HOME_IN,
    create,
    drop_session_network,
    ensure_network,
    ensure_session_network,
    exec_in,
    inspect,
    is_session,
    name_of,
    ready,
    workers,
)
from .context import Launcher, WorkerState, say
from .docker import DockerError
from .logins import prepare_home, read_json, sync_logins_from

ID_RE = re.compile(r"^t-[0-9]{8}-[0-9]{6}-[0-9a-f]{4}$")
SID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
SESSION_EVICT_S = 120


def state_path(state: Launcher, tid: str) -> Path:
    """Return the persistent worker state path."""
    return Path(state.config.state) / (tid + ".json")


def load_state(state: Launcher, tid: str) -> TaskState:
    """Load the persistent task state."""
    try:
        with state_path(state, tid).open(encoding="utf-8") as f:
            return TaskState.read(json.load(f))
    except (OSError, ValueError):
        return TaskState.read({"task": tid, "starts": []})


def save_state(state: Launcher, tid: str, doc: TaskState) -> None:
    """Save the persistent task state."""
    Path(state.config.state).mkdir(exist_ok=True, parents=True)
    atomic_json(state_path(state, tid), doc.document, indent=1)


def make_room(state: Launcher, tid: str) -> None:
    """Reclaim an idle worker slot if necessary."""
    session = is_session(tid)
    live = [
        t
        for t, c in workers(state).items()
        if t and c.state in ("running", "created", "restarting") and is_session(t) == session
    ]
    if tid in live or len(live) < (state.config.max_sessions if session else state.config.max_workers):
        return
    idle = []
    for t in live:
        if state.running.get(t, WorkerState.RUNNING) != WorkerState.RUNNING:
            continue
        if session:
            since = session_idle(state, t)
            if since is not None and since >= SESSION_EVICT_S:
                idle.append((since, t))
        else:
            turn = task_status(state, t).get("turn") or {}
            ended = None if turn.get("running") else turn_end(state, t, turn.get("n"))
            if ended:
                idle.append((time.time() - ended, t))
    if idle:
        stop(state, max(idle)[1], "idle, and another one needs its place")


def ensure_worker(state: Launcher, tid: str) -> None:
    """Ensure the task has a ready worker."""
    deadline = time.monotonic() + 120
    while state.running.get(tid) == WorkerState.STOPPING and time.monotonic() < deadline:
        time.sleep(1)
    if inspect(state, tid) is None:
        make_room(state, tid)
    with state.lock:
        container_record = inspect(state, tid)
        if container_record is None:
            busy = [
                t
                for t, c in workers(state).items()
                if c.state in ("running", "created", "restarting") and is_session(t or "") == is_session(tid)
            ]
            cap, what = (
                (state.config.max_sessions, "SANDBOX_MAX_SESSIONS")
                if is_session(tid)
                else (state.config.max_workers, "SANDBOX_MAX_WORKERS")
            )
            if len(busy) >= cap:
                raise RuntimeError(
                    f"{len(busy)} {'sessions' if is_session(tid) else 'tasks'} already have a "
                    f"container, the most this sandbox allows ({what}={cap}): wait until one is done"
                )
        # before create(): reaper() removes a container in state "created" that is not marked STARTING
        state.running[tid] = WorkerState.STARTING
        try:
            start_container(state, tid, container_record)
        except BaseException:
            state.running.pop(tid, None)
            raise
    deadline = time.monotonic() + state.config.start_timeout
    while time.monotonic() < deadline:
        if ready(state, tid):
            return
        container_record = inspect(state, tid)
        if container_record is None or not container_record["State"]["Running"]:
            raise RuntimeError(f"the worker of {tid} stopped while starting (see `docker logs {name_of(state, tid)}`)")
        time.sleep(1)
    raise RuntimeError(f"the desktop of {tid}'s worker did not come up within {state.config.start_timeout} s")


def start_container(state: Launcher, tid: str, container_record: Document | None) -> None:
    """Create or start the worker container."""
    if container_record is None:
        prepare_home(state, tid)
        st = load_state(state, tid)
        if is_session(tid):
            st = st.with_key(secrets_mod.token_urlsafe(24))
            save_state(state, tid, st)
            ensure_session_network(state, tid)
        else:
            ensure_network(state)
        create(state, tid, st.key)
        container_record = inspect(state, tid)
    if not cast(Document, container_record)["State"]["Running"]:
        prepare_home(state, tid)
        if is_session(tid):
            ensure_session_network(state, tid)
        state.docker("POST", f"/containers/{name_of(state, tid)}/start")
        st = load_state(state, tid)
        st = st.started(time.time(), name_of(state, tid))
        save_state(state, tid, st)
        say(f"{tid}: worker {name_of(state, tid)} started")


def run_turn(state: Launcher, tid: str, n: int) -> Document:
    """Start a task turn and return its status."""
    if not ID_RE.match(str(tid)) or not isinstance(n, int) or n < 1:
        raise ValueError("task must be a task id and turn a positive number")
    if not (Path(state.config.tasks) / tid / f"turn-{n}.prompt").is_file():
        raise ValueError(f"{tid} has no prompt for turn {n}")
    try:
        ensure_worker(state, tid)
        exec_id, unused_exec_info = exec_in(
            state, tid, ["sandbox-run", "pcctl", "task-run", f"{HOME_IN}/work/tasks/{tid}", str(n)]
        )
        st = load_state(state, tid)
        st = st.turn_started(n, exec_id, time.time())
        save_state(state, tid, st)
    finally:
        with state.lock:
            if state.running.get(tid) == WorkerState.STARTING:
                state.running[tid] = WorkerState.RUNNING
    say(f"{tid}: turn {n} running ({exec_id[:12]})")
    return {"exec": exec_id, "container": name_of(state, tid)}


def task_status(state: Launcher, tid: str) -> Document:
    """Report the task worker and current turn."""
    if not ID_RE.match(str(tid)):
        raise ValueError("not a task id")
    container_record = inspect(state, tid)
    st = load_state(state, tid)
    out: Document = {
        "worker": "absent" if container_record is None else container_record["State"]["Status"],
        "container": name_of(state, tid),
    }
    n = st.last_turn
    if n:
        exec_id = st.turn_exec(n)
        turn = {"n": n, "exec": exec_id, "running": False, "exit": None}
        if container_record is not None and container_record["State"]["Running"]:
            try:
                ex = cast(Document, state.docker("GET", f"/exec/{exec_id}/json"))
                turn["running"], turn["exit"] = bool(ex.get("Running")), ex.get("ExitCode")
            except DockerError:
                pass
        out["turn"] = turn
    return out


def start_session(state: Launcher, sid: str) -> Document:
    """Start the session."""
    if not SID_RE.match(str(sid)):
        raise ValueError("session must be a session id (uuid)")
    wid = "s-" + sid
    try:
        ensure_worker(state, wid)
    finally:
        with state.lock:
            if state.running.get(wid) == WorkerState.STARTING:
                state.running[wid] = WorkerState.RUNNING
    return {
        "url": f"http://{name_of(state, wid)}:8765",
        "key": load_state(state, wid).key,
        "container": name_of(state, wid),
    }


def end_session(state: Launcher, sid: str) -> Document:
    """Request removal of the session worker."""
    if not SID_RE.match(str(sid)):
        raise ValueError("session must be a session id (uuid)")
    if inspect(state, "s-" + sid) is not None:
        threading.Thread(target=partial(stop, state), args=("s-" + sid, "the session ended"), daemon=True).start()
    return {"ok": True}


def session_idle(state: Launcher, wid: str) -> float | None:
    """Measure how long a session has been idle."""
    doc = SessionRecord.read(read_json(str(Path(state.config.sessions_log) / wid[2:] / "session.json")) or {})
    if doc.ended:
        return 10**9
    if doc.busy:
        return None
    last = doc.last or (load_state(state, wid).starts or [time.time()])[-1]
    return time.time() - last


def stop(state: Launcher, tid: str, why: str) -> None:
    """Stop and remove a worker."""
    with state.lock:
        if state.running.get(tid) == WorkerState.STOPPING:
            return
        state.running[tid] = WorkerState.STOPPING
    try:
        say(f"{tid}: stopping its worker ({why})")
        try:
            state.docker("POST", f"/containers/{name_of(state, tid)}/stop?t=40", timeout=90)
        except DockerError as e:
            if e.status != 404:
                raise
        sync_logins_from(state, tid)
        try:
            state.docker("DELETE", f"/containers/{name_of(state, tid)}?v=0")
        except DockerError as e:
            if e.status != 404:
                raise
        if is_session(tid):
            drop_session_network(state, tid)
        st = load_state(state, tid)
        st = st.stopped(time.time())
        save_state(state, tid, st)
        say(f"{tid}: worker removed (its home stays in {state.config.workers_volume}/{tid})")
    finally:
        with state.lock:
            state.running.pop(tid, None)


def turn_end(state: Launcher, tid: str, n: int | None) -> float | None:
    """Read the end time of a task turn."""
    if not n:
        return None
    try:
        return (Path(state.config.tasks) / tid / f"turn-{n}.exit").stat().st_mtime
    except OSError:
        return None
