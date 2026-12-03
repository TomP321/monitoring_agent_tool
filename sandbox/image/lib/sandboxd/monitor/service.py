"""Program service loop."""

import contextlib
import threading
import time
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path

from .agent_usage import AgentUsage, poll_agents
from .configuration import (
    SOURCES,
    USAGE_SILENT_AFTER,
    Config,
)
from .context import Monitor, event, say
from .machines import Workers, poll_workers
from .sessions import Sessions, poll_sessions
from .tails import Tail, poll_tail
from .videos import Videos, poll_videos, prune_videos


def mirror(state: Monitor) -> None:
    """Continuously mirror the sandbox records."""
    tails = [Tail(state, name, Path(state.config.src) / rel) for name, rel in SOURCES.items()]
    videos = Videos(state)
    agents = AgentUsage(state)
    sessions = Sessions(state)
    machines = Workers(state)
    usage_alive: bool | None = None
    n = 0
    while True:
        n += 1
        for t in tails:
            try:
                poll_tail(t)
            except Exception as e:
                say(f"{t.name}: {type(e).__name__}: {e}")
            with state.state_lock:
                state.status["sources"][t.name] = {"lines_copied": t.lines, "last_line": t.last}
        usage_tail = next(t for t in tails if t.name == "usage")
        alive = usage_tail.last is not None and time.time() - usage_tail.last < USAGE_SILENT_AFTER
        if usage_tail.last is not None and usage_alive is not None and alive != usage_alive:
            event(state, "usage_sampling_resumed" if alive else "usage_sampling_silent")
        if usage_tail.last is not None:
            usage_alive = alive
        if n % 10 == 0:
            try:
                poll_agents(agents)
            except Exception as e:
                say(f"agents: {type(e).__name__}: {e}")
            with state.state_lock:
                state.status["agents"] = {"records": agents.records, "files": len(agents.files)}
        try:
            poll_workers(machines, n)
        except Exception as e:
            say(f"workers: {type(e).__name__}: {e}")
        if n % 5 == 0:
            try:
                poll_sessions(sessions)
            except Exception as e:
                say(f"sessions: {type(e).__name__}: {e}")
        if n % 3 == 0:
            try:
                poll_videos(videos)
                if n % 600 == 0:
                    prune_videos(videos)
            except Exception as e:
                say(f"videos: {type(e).__name__}: {e}")
        time.sleep(1)


def serve(state: Monitor) -> int:
    """Run the service with the supplied state."""
    Path(state.config.store).mkdir(exist_ok=True, parents=True)
    if not Path(state.config.src).is_dir():
        say(f"{state.config.src} is not there: mount the sandbox's home volume read-only at that path")
        return 1
    try:
        keys = state.gateway.load_keys(
            {"PCCTL_GATEWAY_KEYS": state.config.keys_file or "", "PCCTL_GATEWAY_KEY": state.config.gateway_key}
        )
    except (ValueError, OSError) as e:
        say(f"API keys: {e}")
        return 2
    event(state, "monitor_started", source=state.config.src)
    threading.Thread(target=partial(mirror, state), daemon=True, name="mirror").start()
    host, port = state.gateway.parse_listen(state.config.listen)
    gw = state.gateway.Gateway(keys, keys_file=state.config.keys_file)
    from .http import make_handler

    httpd = ThreadingHTTPServer((host, port), make_handler(state, gw))
    httpd.daemon_threads = True
    say(
        f"monitor: copying {state.config.src} -> {state.config.store}; answering on http://{host}:{port}/monitor/ with {len(keys)} API key(s)"
    )
    with contextlib.suppress(KeyboardInterrupt):
        httpd.serve_forever()
    return 0


def main() -> int:
    """Run the command."""
    return serve(Monitor(Config.from_env()))
