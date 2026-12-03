import os
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import cast

from ..common import Document
from .context import WorkerState, say
from .docker import DockerError
from .workers import Workers


class Launcher(Workers):
    def reaper(self) -> None:
        """Stops the workers whose agent has answered and that stayed idle; keeps the logins in step."""
        n = 0
        while True:
            time.sleep(10)
            n += 1
            try:
                if n % 30 == 1:
                    self.sweep_networks()
                self.sync_logins()
                for tid, c in self.workers().items():
                    if not tid or self.running.get(tid) in (WorkerState.STARTING, WorkerState.STOPPING):
                        continue
                    if c.state != "running":
                        if c.state in ("exited", "dead", "created"):
                            threading.Thread(target=self.stop, args=(tid, "not running"), daemon=True).start()
                        continue
                    with self.lock:
                        self.running.setdefault(tid, WorkerState.RUNNING)
                    if self.is_session(tid):
                        idle = self.session_idle(tid)
                        if idle is not None and idle >= self.config.session_idle_s:
                            threading.Thread(
                                target=self.stop, args=(tid, f"session idle for {int(idle)} s"), daemon=True
                            ).start()
                        continue
                    s = self.task_status(tid)
                    turn = s.get("turn") or {}
                    if turn.get("running"):
                        continue
                    st = self.load_state(tid)
                    ended = self.turn_end(tid, turn.get("n")) or (st.starts[-1] if st.starts else 0)
                    if time.time() - ended >= self.config.idle_s:
                        threading.Thread(
                            target=self.stop, args=(tid, f"idle for {self.config.idle_s} s"), daemon=True
                        ).start()
            except Exception as e:
                say(f"reaper: {type(e).__name__}: {e}")

    def token(self) -> str:
        try:
            with Path(self.config.token_file).open(encoding="utf-8") as f:
                return f.read().strip()
        except OSError:
            return ""

    def main(self) -> int:
        if not self.config.image:
            say("SANDBOX_IMAGE is not set: the workers' image is unknown")
            return 2
        if len(self.token()) < 16:
            say(f"{self.config.token_file} is missing or shorter than 16 characters: nobody could use this service")
            return 2
        try:
            v = cast(Document, self.docker("GET", "/version"))
            say(
                f"Docker {v.get('Version')} (API {v.get('ApiVersion')}); workers from {self.config.image}, network {self.config.network}, "
                f"at most {self.config.max_workers}, {self.config.cpus or 'all'} CPUs and {self.config.memory or 'unlimited'} memory each, "
                f"graphics card: {self.config.gpu or 'none'}, "
                f"removed after {self.config.idle_s} s idle"
            )
        except (OSError, DockerError) as e:
            say(f"cannot reach Docker at {self.config.docker}: {e}")
            return 2
        Path(self.config.state).mkdir(exist_ok=True, parents=True)
        for root in (
            self.config.tasks,
            self.config.workers,
        ):  # new volumes belong to root: the gateway and agents write as agent
            try:
                if Path(root).stat().st_uid != self.config.uid:
                    os.chown(root, self.config.uid, self.config.gid)
            except OSError as e:
                say(f"cannot give {root} to the agent user: {e}")
        self.ensure_network()
        threading.Thread(target=self.reaper, daemon=True, name="reaper").start()
        host, _, port = self.config.listen.rpartition(":")
        from .http import make_handler

        httpd = ThreadingHTTPServer((host or "0.0.0.0", int(port)), make_handler(self))
        httpd.daemon_threads = True
        httpd.serve_forever()
        return 0


def main() -> int:
    from .config import Config

    return Launcher(Config.from_env()).main()
