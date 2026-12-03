"""Typed boundary to the installed pcctl package."""

import importlib
import sys
from collections.abc import Callable, Mapping
from http.server import BaseHTTPRequestHandler
from types import ModuleType
from typing import Protocol, cast

from .common import Document


class JournalAPI(Protocol):
    """The installed journal interface."""

    def format_entry(self, e: Document, *, color: bool = False, date: bool = False) -> str:
        """Format a journal entry."""
        ...

    def parse_when(self, text: str, now: float | None = None) -> float:
        """Parse a time filter."""
        ...

    def make_filter(self, **kwargs: object) -> Callable[[Document], bool]:
        """Build a journal entry predicate."""
        ...


class GatewayHandler(BaseHTTPRequestHandler):
    """The installed gateway HTTP handler interface."""

    def answer(
        self, status: int, body: object = None, headers: dict[str, str] | None = None, ctype: str = "application/json"
    ) -> None:
        """Send an HTTP response."""
        raise NotImplementedError

    def refuse(self, status: int, message: str, headers: dict[str, str] | None = None) -> None:
        """Send an HTTP error."""
        raise NotImplementedError

    def allowed(self) -> str | None:
        """Check request authorization."""
        raise NotImplementedError

    def send_file(self, target: str) -> None:
        """Send the requested file."""
        raise NotImplementedError


class GatewayAPI(Protocol):
    """The installed gateway module interface."""

    def load_keys(self, environ: Mapping[str, str]) -> dict[str, str]:
        """Load configured API keys."""
        ...

    def parse_listen(self, text: str) -> tuple[str, int]:
        """Parse the listening address."""
        ...

    def Gateway(self, keys: dict[str, str], keys_file: str | None = None) -> object:
        """Construct the installed gateway."""
        ...

    def make_handler(self, gw: object) -> type[GatewayHandler]:
        """Build the HTTP request handler."""
        ...


def import_pcctl(name: str, root: str) -> ModuleType:
    """Import a module from the installed pcctl package."""
    if sys.path[0:1] != [root]:
        sys.path.insert(0, root)
    return importlib.import_module("pcctl." + name)


def gateway(root: str) -> GatewayAPI:
    """Load the installed gateway interface."""
    return cast(GatewayAPI, import_pcctl("gateway", root))


def journal(root: str) -> JournalAPI:
    """Load the installed journal interface."""
    return cast(JournalAPI, import_pcctl("journal", root))


class RecorderConnection(Protocol):
    """The recording daemon connection interface."""

    def call(self, method: str, **params: object) -> Document:
        """Call the recording daemon."""
        ...


class ClientAPI(Protocol):
    """The installed daemon client interface."""

    DaemonError: type[Exception]
    DaemonUnavailable: type[Exception]

    def Client(self, name: str, *, autostart: bool, timeout: float) -> RecorderConnection:
        """Construct a daemon connection."""
        ...


def recorder_client(root: str) -> ClientAPI:
    """Load the installed recording client interface."""
    return cast(ClientAPI, import_pcctl("client", root))


def redactor(root: str) -> Callable[[str], str]:
    """Load the installed journal redactor."""
    try:
        return cast(Callable[[str], str], import_pcctl("activity", root).redact)
    except Exception:  # the trail matters more than blanking secrets in it
        return str
