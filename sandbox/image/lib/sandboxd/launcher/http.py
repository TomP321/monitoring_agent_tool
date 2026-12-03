"""The HTTP API."""

import hmac
import json
import sys
import time
from http.server import BaseHTTPRequestHandler

from .containers import workers
from .context import Launcher, token
from .workers import end_session, run_turn, start_session, task_status


def make_handler(launcher: Launcher) -> type[BaseHTTPRequestHandler]:
    """Build the HTTP request handler."""

    class Handler(BaseHTTPRequestHandler):
        """Request handler for this process."""

        protocol_version = "HTTP/1.1"
        server_version = "sandbox-launcher"

        def log_message(self, fmt: str, *args: object) -> None:
            """Log the HTTP request."""
            if self.command == "GET" and args[1:2] == ("200",):
                return  # the gateway asks about a running task every second
            sys.stderr.write(f"{time.strftime('%H:%M:%S')} {fmt % args}\n")

        def answer(self, code: int, doc: object) -> None:
            """Send an HTTP response."""
            body = json.dumps(doc).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def allowed(self) -> bool:
            """Check request authorization."""
            want = token(launcher)
            auth = self.headers.get("Authorization") or ""
            given = auth[7:].strip() if auth[:7].lower() == "bearer " else ""
            if len(want) >= 16 and given and hmac.compare_digest(want.encode(), given.encode()):
                return True
            self.answer(401, {"error": "unauthorized"})
            return False

        def do_GET(self) -> None:
            """Handle a GET request."""
            if self.path == "/healthz":
                return self.answer(200, {"ok": True})
            if not self.allowed():
                return None
            try:
                if self.path.startswith("/task/"):
                    return self.answer(200, task_status(launcher, self.path[6:]))
                if self.path == "/workers":
                    return self.answer(
                        200,
                        {
                            t: {"state": c.state, "status": c.status, "name": c.name}
                            for t, c in workers(launcher).items()
                        },
                    )
            except ValueError as e:
                return self.answer(400, {"error": str(e)})
            except Exception as e:
                return self.answer(500, {"error": f"{type(e).__name__}: {e}"})
            self.answer(404, {"error": "not found"})
            return None

        def do_POST(self) -> None:
            """Handle a POST request."""
            if not self.allowed():
                return None
            try:
                length = int(self.headers.get("Content-Length") or 0)
                doc = json.loads(self.rfile.read(min(length, 65536)) or b"{}")
                if self.path == "/turn":
                    return self.answer(200, run_turn(launcher, doc.get("task"), doc.get("turn")))
                if self.path == "/session":
                    return self.answer(200, start_session(launcher, doc.get("session")))
                if self.path == "/session/end":
                    return self.answer(200, end_session(launcher, doc.get("session")))
            except (ValueError, RuntimeError) as e:
                return self.answer(409 if isinstance(e, RuntimeError) else 400, {"error": str(e)})
            except Exception as e:
                return self.answer(500, {"error": f"{type(e).__name__}: {e}"})
            self.answer(404, {"error": "not found"})
            return None

    return Handler
