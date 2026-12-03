import contextlib
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path

from .agent_usage import AgentUsage
from .config import (
    SOURCES,
    USAGE_SILENT_AFTER,
    Config,
)
from .context import say
from .machines import Workers
from .sessions import Sessions
from .tails import Tail
from .usage import Reports
from .videos import Videos


class Monitor(Reports):
    def mirror(self) -> None:
        tails = [Tail(self, name, Path(self.config.src) / rel) for name, rel in SOURCES.items()]
        videos = Videos(self)
        agents = AgentUsage(self)
        sessions = Sessions(self)
        machines = Workers(self)
        usage_alive: bool | None = None
        n = 0
        while True:
            n += 1
            for t in tails:
                try:
                    t.poll()
                except Exception as e:
                    say(f"{t.name}: {type(e).__name__}: {e}")
                with self.state_lock:
                    self.status["sources"][t.name] = {"lines_copied": t.lines, "last_line": t.last}
            usage_tail = next(t for t in tails if t.name == "usage")
            alive = usage_tail.last is not None and time.time() - usage_tail.last < USAGE_SILENT_AFTER
            if usage_tail.last is not None and usage_alive is not None and alive != usage_alive:
                self.event("usage_sampling_resumed" if alive else "usage_sampling_silent")
            if usage_tail.last is not None:
                usage_alive = alive
            if n % 10 == 0:
                try:
                    agents.poll()
                except Exception as e:
                    say(f"agents: {type(e).__name__}: {e}")
                with self.state_lock:
                    self.status["agents"] = {"records": agents.records, "files": len(agents.files)}
            try:
                machines.poll(n)
            except Exception as e:
                say(f"workers: {type(e).__name__}: {e}")
            if n % 5 == 0:
                try:
                    sessions.poll()
                except Exception as e:
                    say(f"sessions: {type(e).__name__}: {e}")
            if n % 3 == 0:
                try:
                    videos.poll()
                    if n % 600 == 0:
                        videos.prune()
                except Exception as e:
                    say(f"videos: {type(e).__name__}: {e}")
            time.sleep(1)

    def main(self) -> int:
        Path(self.config.store).mkdir(exist_ok=True, parents=True)
        if not Path(self.config.src).is_dir():
            say(f"{self.config.src} is not there: mount the sandbox's home volume read-only at that path")
            return 1
        try:
            keys = self.gateway.load_keys(
                {"PCCTL_GATEWAY_KEYS": self.config.keys_file or "", "PCCTL_GATEWAY_KEY": self.config.gateway_key}
            )
        except (ValueError, OSError) as e:
            say(f"API keys: {e}")
            return 2
        self.event("monitor_started", source=self.config.src)
        threading.Thread(target=self.mirror, daemon=True, name="mirror").start()
        host, port = self.gateway.parse_listen(self.config.listen)
        gw = self.gateway.Gateway(keys, keys_file=self.config.keys_file)
        from .http import make_handler

        httpd = ThreadingHTTPServer((host, port), make_handler(self, gw))
        httpd.daemon_threads = True
        say(
            f"monitor: copying {self.config.src} -> {self.config.store}; answering on http://{host}:{port}/monitor/ with {len(keys)} API key(s)"
        )
        with contextlib.suppress(KeyboardInterrupt):
            httpd.serve_forever()
        return 0


def main() -> int:
    return Monitor(Config.from_env()).main()
