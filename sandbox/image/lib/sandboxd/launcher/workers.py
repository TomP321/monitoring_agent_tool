import json
import re
import secrets as secrets_mod
import threading
import time
from pathlib import Path
from typing import cast

from ..common import Document, atomic_json
from ..records import SessionRecord, TaskState
from .containers import HOME_IN
from .context import WorkerState, say
from .docker import DockerError
from .logins import Logins, read_json

ID_RE = re.compile(r"^t-[0-9]{8}-[0-9]{6}-[0-9a-f]{4}$")
SID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
SESSION_EVICT_S = 120  # a session this quiet gives way when another needs the last place (see make_room)


class Workers(Logins):
    def state_path(self, tid: str) -> Path:
        return Path(self.config.state) / (tid + ".json")

    def load_state(self, tid: str) -> TaskState:
        try:
            with self.state_path(tid).open(encoding="utf-8") as f:
                return TaskState.read(json.load(f))
        except (OSError, ValueError):
            return TaskState.read({"task": tid, "starts": []})

    def save_state(self, tid: str, doc: TaskState) -> None:
        Path(self.config.state).mkdir(exist_ok=True, parents=True)
        atomic_json(self.state_path(tid), doc.document, indent=1)

    def make_room(self, tid: str) -> None:
        """At the limit, the container that has been idle the longest gives its place to the new one instead of
        keeping it until SANDBOX_WORKER_IDLE_S: a task whose agent has answered (a reply starts a new container on
        the same home), a session without calls for SESSION_EVICT_S. Nothing that is working is touched."""
        session = self.is_session(tid)
        live = [
            t
            for t, c in self.workers().items()
            if t and c.state in ("running", "created", "restarting") and self.is_session(t) == session
        ]
        if tid in live or len(live) < (self.config.max_sessions if session else self.config.max_workers):
            return
        idle = []
        for t in live:
            if self.running.get(t, WorkerState.RUNNING) != WorkerState.RUNNING:
                continue
            if session:
                since = self.session_idle(t)
                if since is not None and since >= SESSION_EVICT_S:
                    idle.append((since, t))
            else:
                turn = self.task_status(t).get("turn") or {}
                ended = None if turn.get("running") else self.turn_end(t, turn.get("n"))
                if ended:
                    idle.append((time.time() - ended, t))
        if idle:
            self.stop(max(idle)[1], "idle, and another one needs its place")

    def ensure_worker(self, tid: str) -> None:
        """The task's worker, running and with its desktop up. Raises RuntimeError with a reason a person reads.
        The caller marks it "running" once the turn is recorded (until then the reaper leaves it alone)."""
        deadline = time.monotonic() + 120
        while self.running.get(tid) == WorkerState.STOPPING and time.monotonic() < deadline:
            time.sleep(1)  # being removed right now: start it again afterwards
        if self.inspect(tid) is None:
            self.make_room(tid)
        with self.lock:
            info = self.inspect(tid)
            if info is None:
                busy = [
                    t
                    for t, c in self.workers().items()
                    if c.state in ("running", "created", "restarting")
                    and self.is_session(t or "") == self.is_session(tid)
                ]
                cap, what = (
                    (self.config.max_sessions, "SANDBOX_MAX_SESSIONS")
                    if self.is_session(tid)
                    else (self.config.max_workers, "SANDBOX_MAX_WORKERS")
                )
                if len(busy) >= cap:
                    raise RuntimeError(
                        f"{len(busy)} {'sessions' if self.is_session(tid) else 'tasks'} already have a "
                        f"container, the most this sandbox allows ({what}={cap}): wait until one is done"
                    )
            # before create(): reaper() removes a container in state "created" that is not marked STARTING
            self.running[tid] = WorkerState.STARTING
            try:
                self.start_container(tid, info)
            except BaseException:
                self.running.pop(tid, None)
                raise
        deadline = time.monotonic() + self.config.start_timeout
        while time.monotonic() < deadline:
            if self.ready(tid):
                return
            info = self.inspect(tid)
            if info is None or not info["State"]["Running"]:
                raise RuntimeError(
                    f"the worker of {tid} stopped while starting (see `docker logs {self.name_of(tid)}`)"
                )
            time.sleep(1)
        raise RuntimeError(f"the desktop of {tid}'s worker did not come up within {self.config.start_timeout} s")

    def start_container(self, tid: str, info: Document | None) -> None:
        """Create the worker's container when it is missing, and start it when it is not running.

        Args:
            tid: the task or session id.
            info: the container's inspection, None when it does not exist.
        """
        if info is None:
            self.prepare_home(tid)
            st = self.load_state(tid)
            if self.is_session(tid):
                st = st.with_key(secrets_mod.token_urlsafe(24))
                self.save_state(tid, st)
                self.ensure_session_network(tid)
            else:
                self.ensure_network()
            self.create(tid, st.key)
            info = self.inspect(tid)
        if not cast(Document, info)["State"]["Running"]:
            self.prepare_home(tid)  # a renewed login since the last time
            if self.is_session(tid):
                self.ensure_session_network(tid)
            self.docker("POST", f"/containers/{self.name_of(tid)}/start")
            st = self.load_state(tid)
            st = st.started(time.time(), self.name_of(tid))
            self.save_state(tid, st)
            say(f"{tid}: worker {self.name_of(tid)} started")

    def run_turn(self, tid: str, n: int) -> Document:
        if not ID_RE.match(str(tid)) or not isinstance(n, int) or n < 1:
            raise ValueError("task must be a task id and turn a positive number")
        if not (Path(self.config.tasks) / tid / f"turn-{n}.prompt").is_file():
            raise ValueError(f"{tid} has no prompt for turn {n}")
        try:
            self.ensure_worker(tid)
            exec_id, _ = self.exec_in(tid, ["sandbox-run", "pcctl", "task-run", f"{HOME_IN}/work/tasks/{tid}", str(n)])
            st = self.load_state(tid)
            st = st.turn_started(n, exec_id, time.time())
            self.save_state(tid, st)
        finally:
            with self.lock:
                if self.running.get(tid) == WorkerState.STARTING:
                    self.running[tid] = WorkerState.RUNNING
        say(f"{tid}: turn {n} running ({exec_id[:12]})")
        return {"exec": exec_id, "container": self.name_of(tid)}

    def task_status(self, tid: str) -> Document:
        if not ID_RE.match(str(tid)):
            raise ValueError("not a task id")
        info = self.inspect(tid)
        st = self.load_state(tid)
        out: Document = {
            "worker": "absent" if info is None else info["State"]["Status"],
            "container": self.name_of(tid),
        }
        n = st.last_turn
        if n:
            exec_id = st.turn_exec(n)
            turn = {"n": n, "exec": exec_id, "running": False, "exit": None}
            if info is not None and info["State"]["Running"]:
                try:
                    ex = cast(Document, self.docker("GET", f"/exec/{exec_id}/json"))
                    turn["running"], turn["exit"] = bool(ex.get("Running")), ex.get("ExitCode")
                except DockerError:
                    pass
            out["turn"] = turn
        return out

    def start_session(self, sid: str) -> Document:
        if not SID_RE.match(str(sid)):
            raise ValueError("session must be a session id (uuid)")
        wid = "s-" + sid
        try:
            self.ensure_worker(wid)
        finally:
            with self.lock:
                if self.running.get(wid) == WorkerState.STARTING:
                    self.running[wid] = WorkerState.RUNNING
        return {
            "url": f"http://{self.name_of(wid)}:8765",
            "key": self.load_state(wid).key,
            "container": self.name_of(wid),
        }

    def end_session(self, sid: str) -> Document:
        if not SID_RE.match(str(sid)):
            raise ValueError("session must be a session id (uuid)")
        if self.inspect("s-" + sid) is not None:
            threading.Thread(target=self.stop, args=("s-" + sid, "the session ended"), daemon=True).start()
        return {"ok": True}

    def session_idle(self, wid: str) -> float | None:
        """Seconds the session has been idle, or None while a call runs; ended sessions are idle for good."""
        doc = SessionRecord.read(read_json(str(Path(self.config.sessions_log) / wid[2:] / "session.json")) or {})
        if doc.ended:
            return 10**9
        if doc.busy:
            return None
        last = doc.last or (self.load_state(wid).starts or [time.time()])[-1]
        return time.time() - last

    def stop(self, tid: str, why: str) -> None:
        with self.lock:
            if self.running.get(tid) == WorkerState.STOPPING:
                return
            self.running[tid] = WorkerState.STOPPING
        try:
            say(f"{tid}: stopping its worker ({why})")
            try:
                self.docker("POST", f"/containers/{self.name_of(tid)}/stop?t=40", timeout=90)
            except DockerError as e:
                if e.status != 404:
                    raise
            self.sync_logins_from(tid)
            try:
                self.docker("DELETE", f"/containers/{self.name_of(tid)}?v=0")
            except DockerError as e:
                if e.status != 404:
                    raise
            if self.is_session(tid):
                self.drop_session_network(tid)
            st = self.load_state(tid)
            st = st.stopped(time.time())
            self.save_state(tid, st)
            say(f"{tid}: worker removed (its home stays in {self.config.workers_volume}/{tid})")
        finally:
            with self.lock:
                self.running.pop(tid, None)

    def turn_end(self, tid: str, n: int | None) -> float | None:
        if not n:
            return None
        try:
            return (Path(self.config.tasks) / tid / f"turn-{n}.exit").stat().st_mtime
        except OSError:
            return None
