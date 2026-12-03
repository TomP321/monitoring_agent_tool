"""Gateway command and HTTP server startup."""

import contextlib
import signal
import sys
import threading
from http.server import ThreadingHTTPServer

from .. import __version__
from . import configuration
from .auth import load_keys
from .http import make_handler
from .state import Gateway


def parse_listen(text: str) -> tuple[str, int]:
    """Parse the requested host and port."""
    host, sep, port = str(text).rpartition(":")
    if not sep:
        host, port = "127.0.0.1", text
    return host.strip("[]") or "0.0.0.0", int(port)


def main(listen: str = "127.0.0.1:8765", *, no_auth: bool = False) -> int:
    """Serve the authenticated HTTP gateway."""
    try:
        host, port = parse_listen(listen)
        settings = configuration.read()
        keys = load_keys(settings.mcp.environ)
    except (ValueError, OSError) as e:
        print(f"pcctl: {e}", file=sys.stderr)
        return 2
    gw = Gateway(keys, no_auth=no_auth, keys_file=settings.keys_file, settings=settings)

    class HTTPServer(ThreadingHTTPServer):
        daemon_threads = True
        allow_reuse_address = True
        request_queue_size = 64

    if ":" in host:
        import socket

        HTTPServer.address_family = socket.AF_INET6
    try:
        httpd = HTTPServer((host, port), make_handler(gw))
    except OSError as e:
        print(f"pcctl: cannot listen on {listen}: {e}", file=sys.stderr)
        return 1
    who = (
        "without authentication (--no-auth)"
        if no_auth
        else f"{len(keys)} API key(s)"
        if keys
        else "no API key configured: loopback clients only"
    )
    print(f"pcctl {__version__} MCP gateway on http://{host}:{port}/mcp, {who}", file=sys.stderr, flush=True)
    signal.signal(signal.SIGTERM, lambda *unused_args: threading.Thread(target=httpd.shutdown, daemon=True).start())
    with contextlib.suppress(KeyboardInterrupt):
        httpd.serve_forever()
    httpd.server_close()
    return 0
