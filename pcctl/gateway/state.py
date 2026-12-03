"""Gateway authentication and session registry."""

import hashlib
import hmac
import sys
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from . import configuration
from .auth import load_keys
from .configuration import MAX_SESSIONS, SESSION_IDLE_S
from .session import RemoteServer


class KeyHeaders(Protocol):
    """The header access shared by dictionaries and HTTP messages."""

    def get(self, name: str) -> str | None:
        """Read a header value."""
        ...


@dataclass(init=False)
class Gateway:
    """State shared by HTTP request handlers."""

    settings: configuration.GatewayConfiguration
    keys: dict[str, str]
    containers: bool
    no_auth: bool
    keys_file: str | None
    keys_stamp: tuple[int, int, int] | None
    sessions: dict[str, RemoteServer]
    lock: threading.Lock
    started: float

    def __init__(
        self,
        keys: dict[str, str] | None = None,
        *,
        no_auth: bool = False,
        keys_file: str | None = None,
        containers: bool | None = None,
        settings: configuration.GatewayConfiguration | None = None,
    ) -> None:
        self.settings = settings or configuration.read()
        self.keys = keys or {}
        self.containers = self.settings.session_containers if containers is None else containers
        self.no_auth = no_auth
        self.keys_file = keys_file  # re-read when it changes: keys are added and revoked without a restart
        self.keys_stamp = self.stamp()
        self.sessions = {}
        self.lock = threading.Lock()
        self.started = time.time()

    def stamp(self) -> tuple[int, int, int] | None:
        """Identify the current API key file revision."""
        return stamp(self)

    def refresh_keys(self) -> None:
        """Reload authentication keys when the file changes."""
        refresh_keys(self)

    def authenticate(self, headers: KeyHeaders, peer: str) -> str | None:
        """Name of the key that opens the door, or None."""
        return authenticate(self, headers, peer)

    def session(self, sid: str | None, key_name: str, peer: str, *, create: bool = False) -> RemoteServer | None:
        """Find or establish the session and expire idle ones."""
        return session(self, sid, key_name, peer, create=create)

    def drop(self, sid: str | None) -> bool:
        """Close the client session and release its state."""
        return drop(self, sid)

    def by_log_id(self, sid: str) -> RemoteServer | None:
        """Find the client session by its persistent record id."""
        return by_log_id(self, sid)


def stamp(gateway: Gateway) -> tuple[int, int, int] | None:
    """Identify the current API key file revision."""
    try:
        st = Path(gateway.keys_file).stat() if gateway.keys_file else None
        return (st.st_mtime_ns, st.st_size, st.st_ino) if st else None
    except OSError:
        return None


def refresh_keys(gateway: Gateway) -> None:
    """Reload authentication keys when the file changes."""
    stamp = gateway.stamp()
    if stamp == gateway.keys_stamp:
        return
    gateway.keys_stamp = stamp
    try:
        gateway.keys = load_keys()
        print(f"API keys reloaded: {len(gateway.keys)}", file=sys.stderr, flush=True)
    except (ValueError, OSError) as e:  # a broken file locks everybody out rather than letting anybody in
        gateway.keys = {"\0unusable": "none"}
        print(f"API keys file unusable, all requests refused: {e}", file=sys.stderr, flush=True)


def authenticate(gateway: Gateway, headers: KeyHeaders, peer: str) -> str | None:
    """Name of the key that opens the door, or None."""
    if gateway.no_auth:
        return "no-auth"
    gateway.refresh_keys()
    given = (headers.get("X-API-Key") or "").strip()
    auth = headers.get("Authorization") or ""
    if not given and auth[:7].lower() == "bearer ":
        given = auth[7:].strip()
    if not gateway.keys:  # nothing configured: the machine itself only
        return "local" if peer in ("127.0.0.1", "::1") else None
    found = None
    digest = "sha256:" + hashlib.sha256(given.encode()).hexdigest()
    for key, name in gateway.keys.items():  # every key is compared, whatever the outcome
        if hmac.compare_digest(key.encode(), (digest if key.startswith("sha256:") else given).encode()):
            found = name
    return found if given else None


def session(
    gateway: Gateway, sid: str | None, key_name: str, peer: str, *, create: bool = False
) -> RemoteServer | None:
    """Find or establish the session and expire idle ones."""
    with gateway.lock:
        now = time.monotonic()
        for old in [k for k, s in gateway.sessions.items() if now - s.used > SESSION_IDLE_S]:
            gateway.sessions.pop(old).daemon.close()
        if create:
            if len(gateway.sessions) >= MAX_SESSIONS:
                oldest = min(gateway.sessions, key=lambda k: gateway.sessions[k].used)
                gateway.sessions.pop(oldest).daemon.close()
            sid = str(uuid.uuid4())  # also the name of the session's folder (sessionlog)
            gateway.sessions[sid] = RemoteServer(sid, key_name, peer, settings=gateway.settings)
            gateway.sessions[sid].containers = gateway.containers
            return gateway.sessions[sid]
        if sid is None:  # a client that keeps no session: one shared by key and address
            sid = f"anon-{key_name}-{peer}"
            if sid not in gateway.sessions:
                gateway.sessions[sid] = RemoteServer(sid, key_name, peer, settings=gateway.settings)
                gateway.sessions[sid].containers = gateway.containers
        return gateway.sessions.get(sid)


def drop(gateway: Gateway, sid: str | None) -> bool:
    """Close the client session and release its state."""
    with gateway.lock:
        s = gateway.sessions.pop(sid, None) if sid is not None else None
    if s:
        s.log.end()
        s.end()
        s.daemon.close()
    return s is not None


def by_log_id(gateway: Gateway, sid: str) -> RemoteServer | None:
    """Find the client session by its persistent record id."""
    with gateway.lock:
        for s in gateway.sessions.values():
            if s.log.id == sid:
                return s
    return None
