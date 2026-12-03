"""The HTTP API."""

import json
import os
import shutil
import time
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from ..pcctl_api import GatewayHandler
from .context import Monitor
from .limits import limit_readings, limits_summary, limits_text
from .records import stored_lines
from .tokens import agent_summary, agents_text
from .usage import usage_summary, usage_text


def make_handler(monitor: Monitor, gw: object) -> type[BaseHTTPRequestHandler]:
    """Build the HTTP request handler."""

    class Handler(GatewayHandler):
        """Request handler for this process."""

        server_version = "sandbox-monitor"

        def text(self, body: str) -> None:
            """Send a plain text HTTP response."""
            return self.answer(200, body.encode(), ctype="text/plain; charset=utf-8")

        def do_GET(self) -> None:
            """Handle a GET request."""
            url = urlsplit(self.path)
            path, q = unquote(url.path), {k: v[-1] for k, v in parse_qs(url.query).items()}
            if path == "/healthz":
                return self.answer(200, {"ok": True})
            if self.allowed() is None:
                return None
            try:
                since = monitor.journal.parse_when(q["since"]) if q.get("since") else None
                until = monitor.journal.parse_when(q["until"]) if q.get("until") else None
                limit = max(1, min(int(q.get("limit") or 200), 20000))
            except ValueError as e:
                return self.refuse(400, str(e))
            as_json = q.get("format") == "json"
            if path == "/monitor/status":
                with monitor.state_lock:
                    doc = json.loads(json.dumps(monitor.status))
                usage = shutil.disk_usage(monitor.config.store)
                doc["store"] = {"path": monitor.config.store, "free_gb": round(usage.free / 1e9, 1)}
                doc["now"] = time.time()
                return self.answer(200, doc)
            if path == "/monitor/log":
                keep = monitor.journal.make_filter(
                    agent=q.get("agent"),
                    ops=q.get("ops"),
                    acts=q.get("changes") == "1",
                    errors=q.get("errors") == "1",
                    grep=q.get("grep"),
                    since=since,
                    until=until,
                    kinds=q.get("kinds"),
                )
                # by the time each operation began: a long command is written down when it ends
                entries = sorted(
                    (e for e in stored_lines(monitor, "journal", since) if e.get("op") and keep(e)),
                    key=lambda e: e["t"],
                )[-limit:]
                if as_json:
                    return self.answer(200, entries)
                return self.text(
                    "\n".join(monitor.journal.format_entry(e, date=True) for e in entries) + "\n"
                    if entries
                    else "No operations recorded match these filters.\n"
                )
            if path == "/monitor/exec":
                grep = (q.get("grep") or "").lower()
                entries = [
                    e
                    for e in stored_lines(monitor, "exec", since)
                    if (since is None or e["t"] >= since)
                    and (until is None or e["t"] <= until)
                    and (not grep or grep in str(e.get("cmd", "")).lower())
                ][-limit:]
                if as_json:
                    return self.answer(200, entries)
                return self.text(
                    "".join(
                        f"{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(e['t']))}  pid {e.get('pid')} "
                        f"(parent {e.get('ppid')}, uid {e.get('uid')})  {e.get('cwd')}  $ {e.get('cmd')}\n"
                        for e in entries
                    )
                    or "No program starts recorded match these filters.\n"
                )
            if path == "/monitor/events":
                try:
                    with (Path(monitor.config.store) / "events.jsonl").open(encoding="utf-8") as f:
                        lines = f.read().splitlines()[-limit:]
                except OSError:
                    lines = []
                return self.answer(200, [json.loads(x) for x in lines])
            if path.rstrip("/") == "/monitor/usage":
                try:
                    step = max(5, int(q.get("step") or 60))
                except ValueError:
                    return self.refuse(400, "step: seconds")
                u = usage_summary(monitor, since, until, step)
                if as_json:
                    return self.answer(200, u)
                return self.text(usage_text(monitor, u, since, until))
            if path.rstrip("/") == "/monitor/limits":
                lim = limits_summary(monitor, since, until)
                if as_json:
                    return self.answer(
                        200,
                        {
                            "summary": lim,
                            "readings": [
                                reading.document()
                                for reading in limit_readings(monitor, since)
                                if (since is None or reading.t >= since) and (until is None or reading.t <= until)
                            ],
                        },
                    )
                return self.text("\n".join(limits_text(lim)) + "\n")
            if path.rstrip("/") == "/monitor/usage/agents":
                by = "model" if q.get("by") == "model" else "session"
                rows, limits = agent_summary(monitor, since, until, by=by)
                if as_json:
                    return self.answer(200, {"rows": rows, "limits": limits})
                return self.text("\n".join(agents_text(rows, limits, by=by)) + "\n")
            if path.rstrip("/") == "/monitor/sessions":
                items = []
                for sid in [entry.name for entry in Path(monitor.config.sessions).iterdir()]:
                    try:
                        with (Path(monitor.config.sessions) / sid / "session.json").open(encoding="utf-8") as f:
                            m = json.load(f)
                    except (OSError, ValueError):
                        continue
                    items.append(
                        {
                            "id": sid,
                            "client": (m.get("client") or {}).get("name"),
                            "key": m.get("key"),
                            "started": m.get("started_at"),
                            "last": m.get("last_at"),
                            "calls": m.get("calls"),
                            "video": (Path(monitor.config.sessions) / sid / "video" / "screen.mp4").exists(),
                        }
                    )
                return self.answer(200, sorted(items, key=lambda i: i["started"] or "", reverse=True))
            if path.startswith("/monitor/sessions/"):
                target = os.path.normpath(os.path.join(monitor.config.sessions, path[len("/monitor/sessions/") :]))  # noqa: PTH118 - historical literal prefix check
                if (
                    not (target == monitor.config.sessions or target.startswith(monitor.config.sessions + os.sep))
                    or not Path(target).exists()
                ):
                    return self.refuse(404, "no such session or file")
                return self.send_file(target)
            if path.rstrip("/") == "/monitor/recordings":
                root, items = os.path.join(monitor.config.store, "videos"), []  # noqa: PTH118 - preserve the original root spelling
                for folder, unused_dirs, names in os.walk(root):
                    for n in names:
                        if n.endswith(".part"):
                            continue
                        p = str(Path(folder) / n)
                        st = Path(p).stat()
                        items.append(
                            {
                                "path": os.path.relpath(p, root),
                                "bytes": st.st_size,
                                "modified": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(st.st_mtime)),
                            }
                        )
                return self.answer(200, sorted(items, key=lambda i: i["modified"]))
            if path.startswith("/monitor/recordings/"):
                root = os.path.join(monitor.config.store, "videos")  # noqa: PTH118 - historical literal prefix check

                target = os.path.normpath(os.path.join(root, path[len("/monitor/recordings/") :]))  # noqa: PTH118 - historical literal prefix check
                if not target.startswith(root + os.sep) or not Path(target).is_file():
                    return self.refuse(404, "no such recording")
                return self.send_file(target)
            return self.refuse(
                404,
                "not found: /monitor/status, /monitor/log, /monitor/exec, /monitor/events, "
                "/monitor/recordings/, /monitor/usage, /monitor/usage/agents, /monitor/sessions/",
            )

        do_HEAD = do_GET

        def read_only(self) -> None:
            """Refuse a write request."""
            if self.allowed() is not None:
                self.refuse(405, "the monitor is read-only", {"Allow": "GET, HEAD"})

        do_POST = do_PUT = do_DELETE = read_only

    return type(
        "Handler",
        (monitor.gateway.make_handler(gw),),
        {
            name: Handler.__dict__[name]
            for name in ("server_version", "text", "do_GET", "do_HEAD", "read_only", "do_POST", "do_PUT", "do_DELETE")
        },
    )
