"""Program service loop."""

import os
import threading
import time
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import cast

from ..common import Document
from .containers import ensure_network, is_session, sweep_networks, workers
from .context import Launcher, WorkerState, say, token
from .docker import DockerError
from .logins import sync_logins
from .workers import load_state, session_idle, stop, task_status, turn_end


def reaper(state: Launcher) -> None:
    """Reap idle workers and synchronize logins."""
    n = 0
    while True:
        time.sleep(10)
        n += 1
        try:
            if n % 30 == 1:
                sweep_networks(state)
            sync_logins(state)
            for tid, c in workers(state).items():
                if not tid or state.running.get(tid) in (WorkerState.STARTING, WorkerState.STOPPING):
                    continue
                if c.state != "running":
                    if c.state in ("exited", "dead", "created"):
                        threading.Thread(target=partial(stop, state), args=(tid, "not running"), daemon=True).start()
                    continue
                with state.lock:
                    state.running.setdefault(tid, WorkerState.RUNNING)
                if is_session(tid):
                    idle = session_idle(state, tid)
                    if idle is not None and idle >= state.config.session_idle_s:
                        threading.Thread(
                            target=partial(stop, state), args=(tid, f"session idle for {int(idle)} s"), daemon=True
                        ).start()
                    continue
                s = task_status(state, tid)
                turn = s.get("turn") or {}
                if turn.get("running"):
                    continue
                st = load_state(state, tid)
                ended = turn_end(state, tid, turn.get("n")) or (st.starts[-1] if st.starts else 0)
                if time.time() - ended >= state.config.idle_s:
                    threading.Thread(
                        target=partial(stop, state), args=(tid, f"idle for {state.config.idle_s} s"), daemon=True
                    ).start()
        except Exception as e:
            say(f"reaper: {type(e).__name__}: {e}")


def serve(state: Launcher) -> int:
    """Run the service with the supplied state."""
    if not state.config.image:
        say("SANDBOX_IMAGE is not set: the workers' image is unknown")
        return 2
    if len(token(state)) < 16:
        say(f"{state.config.token_file} is missing or shorter than 16 characters: nobody could use this service")
        return 2
    try:
        v = cast(Document, state.docker("GET", "/version"))
        say(
            f"Docker {v.get('Version')} (API {v.get('ApiVersion')}); workers from {state.config.image}, network {state.config.network}, "
            f"at most {state.config.max_workers}, {state.config.cpus or 'all'} CPUs and {state.config.memory or 'unlimited'} memory each, "
            f"graphics card: {state.config.gpu or 'none'}, "
            f"removed after {state.config.idle_s} s idle"
        )
    except (OSError, DockerError) as e:
        say(f"cannot reach Docker at {state.config.docker}: {e}")
        return 2
    Path(state.config.state).mkdir(exist_ok=True, parents=True)
    for root in (
        state.config.tasks,
        state.config.workers,
    ):
        try:
            owner = Path(root).stat()
            if (owner.st_uid, owner.st_gid) != (state.config.uid, state.config.gid):
                os.chown(root, state.config.uid, state.config.gid)
        except OSError as e:
            say(f"cannot give {root} to the agent user: {e}")
    ensure_network(state)
    threading.Thread(target=partial(reaper, state), daemon=True, name="reaper").start()
    host, unused_separator, port = state.config.listen.rpartition(":")
    from .http import make_handler

    httpd = ThreadingHTTPServer((host or "0.0.0.0", int(port)), make_handler(state))
    httpd.daemon_threads = True
    httpd.serve_forever()
    return 0


def main() -> int:
    """Run the command."""
    from .configuration import Config

    return serve(Launcher(Config.from_env()))
