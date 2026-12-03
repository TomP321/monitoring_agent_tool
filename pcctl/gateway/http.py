"""MCP HTTP transport and file endpoints."""

import contextlib
import json
import mimetypes
import os
import secrets
import sys
import time
from collections.abc import Mapping
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import cast
from urllib.parse import unquote, urlsplit

from ..client import Client
from .configuration import MAX_BODY, PREFIX_RE
from .paths import from_url
from .state import Gateway


def make_handler(gw: Gateway) -> type[BaseHTTPRequestHandler]:
    """Bind the HTTP transport to one gateway state."""

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "pcctl-gateway"
        sys_version = ""

        def log_message(
            self, fmt: str, *args: object
        ) -> None:  # one line per request on stderr, without keys or bodies
            sys.stderr.write(f"{time.strftime('%H:%M:%S')} {self.peer()} {fmt % args}\n")

        def peer(self) -> str:
            """Read the client address as reported by the proxy."""
            fwd = self.headers.get("X-Forwarded-For") if self.headers else None
            return (fwd.split(",")[0].strip() if fwd else self.client_address[0])[:64]

        def answer(
            self,
            status: int,
            body: object = None,
            headers: Mapping[str, str] | None = None,
            ctype: str = "application/json",
        ) -> None:
            """Write the legacy response headers and body."""
            data = (
                b""
                if body is None
                else (body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode())
            )
            self.send_response(status)
            if data:
                self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if data and self.command != "HEAD":
                self.wfile.write(data)

        def refuse(self, status: int, message: str, headers: Mapping[str, str] | None = None) -> None:
            """Refuse the request and close its connection."""
            self.close_connection = True  # the request body may not have been read
            self.answer(status, {"error": message}, headers)

        def allowed(self) -> str | None:
            """Authenticate this request, responding when it is refused."""
            name = gw.authenticate(self.headers, self.client_address[0])
            if name is None:
                time.sleep(0.3)  # slow down guessing
                self.refuse(
                    401,
                    "missing or wrong API key: send `Authorization: Bearer <key>` or `X-API-Key: <key>`",
                    {"WWW-Authenticate": 'Bearer realm="pcctl"'},
                )
            return name

        def route(self) -> str:
            """Return the decoded URL path."""
            return unquote(urlsplit(self.path).path)

        def do_GET(self) -> None:
            """Handle health, file and session routes."""
            path = self.route()
            if path == "/healthz":
                try:  # alive means: the daemon behind the tools answers
                    c = Client("healthz", autostart=False, timeout=3)
                    c.call("ping")
                    c.close()
                except Exception:
                    return self.answer(503, {"ok": False, "error": "the pcctl daemon does not answer"})
                return self.answer(200, {"ok": True})
            name = self.allowed()
            if name is None:
                return None
            if path == "/mcp":
                return self.answer(
                    405,
                    {"error": "this server answers POST requests only (no event stream)"},
                    {"Allow": "POST, DELETE"},
                )
            if path.startswith("/s/"):
                return self.relay()
            if path.startswith("/files/"):
                target = from_url(path[len("/files/") :], home=str(gw.settings.home))
                if target is not None:
                    return self.send_file(target)
            return self.refuse(
                404, "not found: the endpoints are /mcp, /files/home/<path>, /files/root/<path> and /healthz"
            )

        do_HEAD = do_GET

        def do_DELETE(self) -> None:
            """Close an authenticated session."""
            if self.allowed() is None:
                return None
            if self.route() != "/mcp":
                return self.refuse(404, "not found")
            gw.drop(self.headers.get("Mcp-Session-Id"))
            return self.answer(204)

        def do_PUT(self) -> None:
            """Receive an authenticated file upload."""
            name = self.allowed()
            if name is None:
                return None
            path = self.route()
            if path.startswith("/s/"):
                return self.relay()
            target = (
                from_url(path[len("/files/") :], home=str(gw.settings.home)) if path.startswith("/files/") else None
            )
            if target is None or path.endswith("/"):
                return self.refuse(404, "upload with PUT /files/home/<path> or /files/root/<absolute path>")
            return self.receive_file(target, name)

        def do_POST(self) -> None:
            """Parse and dispatch an authenticated MCP request."""
            name = self.allowed()
            if name is None:
                return None
            if self.route() != "/mcp":
                return self.refuse(404, "not found: POST goes to /mcp")
            try:
                length = int(self.headers.get("Content-Length") or -1)
            except ValueError:
                length = -1
            if length < 0:
                return self.refuse(411, "Content-Length is required")
            if length > MAX_BODY:
                return self.refuse(413, "message too large")
            try:
                msg = json.loads(self.rfile.read(length))
            except ValueError:
                return self.answer(
                    400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}
                )
            batch = msg if isinstance(msg, list) else [msg]
            first = any(isinstance(m, dict) and m.get("method") == "initialize" for m in batch)
            sid = self.headers.get("Mcp-Session-Id")
            sess = gw.session(sid, name, self.peer(), create=first)
            if sess is None:  # expired or unknown: the client starts a new session
                return self.answer(
                    404,
                    {
                        "jsonrpc": "2.0",
                        "id": None,
                        "error": {"code": -32001, "message": "unknown session: initialize again"},
                    },
                )
            host = self.headers.get("X-Forwarded-Host") or self.headers.get("Host")
            if host:
                proto = self.headers.get("X-Forwarded-Proto") or "http"
                prefix = self.headers.get("X-Forwarded-Prefix") or ""
                sess.base_url = f"{proto}://{host}" + (prefix if PREFIX_RE.match(prefix) else "")
                sess.fwd = (proto, host)
            replies = [r for r in (sess.handle(m) for m in batch) if r is not None]
            headers = {"Mcp-Session-Id": sess.sid} if not sess.sid.startswith("anon-") else {}
            if not replies:
                return self.answer(202, None, headers)
            return self.answer(200, replies if isinstance(msg, list) else replies[0], headers)

        def relay(self) -> None:
            """/s/<session>/files/...: a file of that session's container (same key as for this server)."""
            import http.client

            raw = urlsplit(self.path)
            parts = raw.path.split("/", 3)  # "", "s", sid, rest
            sess = gw.by_log_id(parts[2]) if len(parts) == 4 else None
            if sess is None or sess.remote is None or not parts[3].startswith("files/"):
                return self.refuse(404, "no such session machine, or not a file path")
            target = urlsplit(sess.remote.url)
            conn = http.client.HTTPConnection(cast(str, target.hostname), target.port or 80, timeout=600)
            headers = {"Authorization": "Bearer " + sess.remote.key}
            for h in ("Range", "Content-Length", "Content-Type"):
                if self.headers.get(h):
                    headers[h] = self.headers[h]
            try:
                conn.putrequest(
                    self.command, "/" + parts[3] + (("?" + raw.query) if raw.query else ""), skip_accept_encoding=True
                )
                for k, v in headers.items():
                    conn.putheader(k, v)
                conn.endheaders()
                left = int(self.headers.get("Content-Length") or 0) if self.command == "PUT" else 0
                while left > 0:
                    chunk = self.rfile.read(min(1 << 20, left))
                    if not chunk:
                        break
                    conn.send(chunk)
                    left -= len(chunk)
                r = conn.getresponse()
                self.send_response(r.status)
                for k in ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges"):
                    value = r.getheader(k)
                    if value:
                        self.send_header(k, value)
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                while self.command != "HEAD":
                    chunk = r.read(1 << 20)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
            except OSError as e:
                return self.refuse(502, f"the session's machine does not answer: {e}")
            finally:
                conn.close()
            return None

        def send_file(self, path: str) -> None:
            """Serve a folder listing, file or byte range."""
            if Path(path).is_dir():
                try:
                    items = [
                        {
                            "name": n,
                            "dir": (Path(path) / n).is_dir(),
                            "size": (Path(path) / n).stat().st_size if (Path(path) / n).is_file() else None,
                        }
                        for n in sorted([p.name for p in Path(path).iterdir()])
                    ]
                except OSError as e:
                    return self.refuse(403, f"cannot list: {e.strerror}")
                return self.answer(200, {"path": path, "entries": items})
            try:
                f = Path(path).open("rb")  # noqa: SIM115 - response handling holds the file below
            except OSError as e:
                return self.refuse(404 if isinstance(e, FileNotFoundError) else 403, f"{path}: {e.strerror}")
            with f:
                size = os.fstat(f.fileno()).st_size
                start, end, status = 0, size - 1, 200
                rng = self.headers.get("Range") or ""
                if rng.startswith("bytes=") and "," not in rng:  # one range: what video players ask for
                    a, unused_separator, b = rng[6:].partition("-")
                    try:
                        if a == "":
                            start = max(0, size - int(b))
                        else:
                            start, end = int(a), min(int(b), size - 1) if b else size - 1
                    except ValueError:
                        start, end = 0, size - 1
                    if start > end or start >= size:
                        return self.answer(416, None, {"Content-Range": f"bytes */{size}"})
                    status = 206
                self.send_response(status)
                self.send_header("Content-Type", mimetypes.guess_type(path)[0] or "application/octet-stream")
                self.send_header("Content-Length", str(end - start + 1))
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Cache-Control", "no-store")
                if status == 206:
                    self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
                self.end_headers()
                if self.command == "HEAD":
                    return None
                f.seek(start)
                left = end - start + 1
                while left > 0:
                    chunk = f.read(min(1 << 20, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
            return None

        def receive_file(self, path: str, key_name: str) -> None:
            """Receive a file and report its creation or modification."""
            try:
                length = int(self.headers.get("Content-Length") or -1)
            except ValueError:
                length = -1
            if length < 0:
                return self.refuse(411, "Content-Length is required")
            if length > gw.settings.max_upload:
                return self.refuse(413, f"larger than the upload limit of {gw.settings.max_upload >> 20} MB")
            tmp = f"{path}.part-{secrets.token_hex(4)}"
            existed = Path(path).exists()
            try:
                Path(path).parent.mkdir(parents=True, exist_ok=True)
                with Path(tmp).open("wb") as f:
                    left = length
                    while left > 0:
                        chunk = self.rfile.read(min(1 << 20, left))
                        if not chunk:
                            raise ConnectionError("the upload ended early")
                        f.write(chunk)
                        left -= len(chunk)
                Path(tmp).replace(path)
            except (OSError, ConnectionError) as e:
                with contextlib.suppress(OSError):
                    Path(tmp).unlink()
                return self.refuse(500 if isinstance(e, ConnectionError) else 403, f"cannot store {path}: {e}")
            try:  # uploads are changes to the machine: they belong in the journal
                c = Client(f"remote:{key_name}@{self.peer()}", autostart=False, timeout=3)
                c.agent = {"kind": "other", "key": "other:remote-upload"}
                c.call(
                    "hook",
                    event="remote",
                    client=c.name,
                    ops=[
                        {"op": "edit", "d": {"path": path, "kind": "upload" if existed else "create", "bytes": length}}
                    ],
                )
                c.close()
            except Exception:
                pass
            return self.answer(201 if not existed else 200, {"path": path, "bytes": length})

    return Handler
