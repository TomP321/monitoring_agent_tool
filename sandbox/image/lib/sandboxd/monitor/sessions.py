import json
import os
import shutil
import time
from collections.abc import Sequence
from pathlib import Path

from ..common import Document, atomic_json
from ..records import SessionRecord
from .config import (
    BUSY_MAX,
    NOT_DESKTOP,
    SESSIONS_SRC,
)
from .context import say
from .models import VideoState
from .session_media import terminal
from .session_media import video as make_video
from .usage import Reports


class Sessions:
    """Copies the sessions' folders out of the sandbox and completes them with the monitor's own records."""

    def __init__(self, monitor: Reports) -> None:
        self.monitor = monitor
        self.src = str(Path(self.monitor.config.src) / SESSIONS_SRC)
        Path(self.monitor.config.sessions).mkdir(exist_ok=True, parents=True)
        self.seen: dict[str, tuple[int, int]] = {}  # source path -> (size, mtime_ns)

    def poll(self) -> None:
        if Path(self.src).is_dir():
            for folder, _dirs, names in os.walk(self.src):
                (Path(self.monitor.config.sessions) / os.path.relpath(folder, self.src)).mkdir(
                    exist_ok=True, parents=True
                )  # empty ones too
                for n in names:
                    if n.endswith(".tmp"):
                        continue
                    p = str(Path(folder) / n)
                    try:
                        st = Path(p).stat()
                    except OSError:
                        continue
                    key = (st.st_size, st.st_mtime_ns)
                    if self.seen.get(p) == key:
                        continue
                    target = str(Path(self.monitor.config.sessions) / os.path.relpath(p, self.src))
                    try:
                        (Path(target).parent).mkdir(exist_ok=True, parents=True)
                        shutil.copyfile(p, target + ".part")
                        Path(target + ".part").replace(target)
                        self.seen[p] = key
                    except OSError as e:
                        say(f"sessions: cannot copy {p}: {e}")
        for sid in [entry.name for entry in Path(self.monitor.config.sessions).iterdir()]:
            d = str(Path(self.monitor.config.sessions) / sid)
            try:
                with (Path(d) / "session.json").open(encoding="utf-8") as f:
                    meta = SessionRecord.read(json.load(f))
            except (OSError, ValueError):
                continue
            last = meta.ended or meta.last or meta.started
            if not last or time.time() - last < self.monitor.config.session_quiet:
                continue
            if meta.busy and not meta.ended and time.time() - (meta.busy_since or last) < BUSY_MAX:
                continue  # a call (a task) still running: the session is not over
            tids = self.monitor.session_tasks(d)
            alive = [t for t in tids if not self.monitor.worker_state(t).removed]
            if alive and time.time() - last < BUSY_MAX:
                continue  # a task's container still exists: its screen goes on
            ends = [self.monitor.worker_state(t).removed or last for t in tids]
            last = max([last, *ends])
            try:
                with (Path(d) / "monitor.json").open(encoding="utf-8") as f:
                    done = json.load(f)
            except (OSError, ValueError):
                done = {}
            if done.get("for_last") == last and done.get("video") in ("done", "none"):
                continue
            if done.get("for_last") == last and time.time() - done.get("made", 0) < 60:
                continue  # video pending: look again once a minute
            try:
                self.complete(d, meta, last, done, tids)
            except Exception as e:
                say(f"sessions: {sid}: {type(e).__name__}: {e}")

    def complete(self, d: str, meta: SessionRecord, last: float, done: Document, tids: Sequence[str] = ()) -> None:
        start = meta.started or last
        sid = meta.id or Path(d).name
        desktop = bool(set(meta.tools or {}) - NOT_DESKTOP) or not tids
        stores = {t: str(Path(self.monitor.config.workers_store) / t) for t in tids}
        own = "s-" + sid  # the session's own container, if it had one
        own_store = (
            str(Path(self.monitor.config.workers_store) / own)
            if (Path(self.monitor.config.workers_store) / own).is_dir()
            else None
        )
        here = [own_store] if own_store else [self.monitor.config.store]

        def fmt(t: float) -> str:
            return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t))

        if done.get("for_last") != last:
            key = f"remote-{sid[:8]}"
            entries = sorted(
                (
                    e
                    for e in self.monitor.stored_lines("journal", start - 60, here)
                    if (own_store or str(e.get("key", "")).endswith(key)) and start - 5 <= e["t"] <= last + 60
                ),
                key=lambda e: e["t"],
            )
            text = (
                "\n".join(self.monitor.journal.format_entry(e, date=True) for e in entries) + "\n"
                if entries
                else "No journal entries for this session.\n"
            )
            for t, st in stores.items():
                es = sorted(self.monitor.stored_lines("journal", start - 60, [st]), key=lambda e: e["t"])
                text += f"\n# task {t}, in its own container\n" + (
                    "\n".join(self.monitor.journal.format_entry(e, date=True) for e in es) + "\n"
                    if es
                    else "(nothing recorded)\n"
                )
            (Path(d) / "log").mkdir(exist_ok=True, parents=True)
            with (Path(d) / "log" / "journal.log").open("w", encoding="utf-8") as f:
                f.write(text)

            def line(e: Document) -> str:
                return f"{fmt(e['t'])}  pid {e.get('pid')} (parent {e.get('ppid')})  {e.get('cwd')}  $ {e.get('cmd')}\n"

            ex = [e for e in self.monitor.stored_lines("exec", start - 60, here) if start - 2 <= e["t"] <= last + 2]
            text = (
                "# every program started in the session's own container\n"
                if own_store
                else "# every program started in the sandbox while the session ran (by anyone)\n"
            ) + "".join(map(line, ex))
            for t, st in stores.items():
                text += f"\n# task {t}: every program started in its own container\n" + "".join(
                    map(line, sorted(self.monitor.stored_lines("exec", start - 60, [st]), key=lambda e: e["t"]))
                )
            with (Path(d) / "log" / "exec.log").open("w", encoding="utf-8") as f:
                f.write(text)
            parts = []
            for t, st in stores.items():
                ws = self.monitor.worker_state(t)
                t0 = min(ws.starts or [start])
                t1 = ws.removed or last
                u = self.monitor.usage_summary(t0 - 5, t1 + 5, 60, [st])
                # the subscription windows are the account's: what other tasks did at the same time counts too
                u["limits"] = self.monitor.limits_summary(t0, t1, [self.monitor.config.store, st], only_tasks={t})
                rows, lim = self.monitor.agent_summary(t0, t1, by="model", stores=[st])
                u["agents"] = {"by_model": rows, "limits": lim}
                parts.append(
                    f"=== Task {t}: its own container {ws.container or ''}, "
                    f"{fmt(t0)} -> {fmt(t1)} ===\n" + self.monitor.usage_text(u, t0, t1)
                )
            if desktop:
                u = self.monitor.usage_summary(start - 5, last + 5, 60, here)
                # the windows' readings come one per task start and end, the agents' requests one per call: take
                # exactly the session's span, or what the session before or after did would be counted in this one
                u["limits"] = self.monitor.limits_summary(start, last, here)
                rows, lim = self.monitor.agent_summary(start, last, by="model", stores=here)
                u["agents"] = {"by_model": rows, "limits": lim}
                title = (
                    "=== The session's own container (desktop, shell, files) ===\n"
                    if own_store
                    else "=== The sandbox's own container (gateway and desktop tools) ===\n"
                )
                parts.append((title if stores or own_store else "") + self.monitor.usage_text(u, start, last))
            with (Path(d) / "log" / "usage.txt").open("w", encoding="utf-8") as f:
                f.write("\n".join(parts))
        results = []
        if desktop:
            results.append(
                make_video(
                    self.monitor,
                    d,
                    start - 2,
                    last + 2,
                    own_store,
                    str(Path(self.monitor.config.workers_src) / own) if own_store else None,
                )
            )
        for t, st in stores.items():
            ws = self.monitor.worker_state(t)
            results.append(
                make_video(
                    self.monitor,
                    d,
                    min(ws.starts or [start]) - 2,
                    (ws.removed or last) + 2,
                    st,
                    str(Path(self.monitor.config.workers_src) / t),
                    f"screen-{t}.mp4",
                )
            )
        for t, st in stores.items():
            try:
                terminal(d, st, t)
            except OSError as e:
                say(f"sessions: {sid}: terminal recordings of {t}: {e}")
        video = (
            VideoState.PENDING
            if VideoState.PENDING in results
            else VideoState.DONE
            if VideoState.DONE in results
            else VideoState.NONE
        )
        attempts = (done.get("attempts", 0) + 1) if done.get("for_last") == last else 1
        if video == "pending" and attempts > 60:  # about an hour: give up on a video that cannot be read
            video = VideoState.NONE
        doc = {"for_last": last, "video": video, "made": time.time(), "attempts": attempts, "tasks": list(stores)}
        atomic_json(Path(d) / "monitor.json", doc)
        if video == "done" and done.get("video") != "done":
            say(f"sessions: {sid}: screen video ready")
