"""Typed boundary to pcctl, which is installed separately in the image.

The monitor deliberately inherits the existing gateway HTTP implementation:
its digest keys, key-file reload, file/range responses and authentication errors
are different from the launcher's private Bearer-token API.
"""

import importlib
import sys
from collections.abc import Callable, Mapping
from http.server import BaseHTTPRequestHandler
from types import ModuleType
from typing import Protocol, cast

from .common import Document


class JournalAPI(Protocol):
    def format_entry(self, e: Document, color: bool = False, date: bool = False) -> str: ...
    def parse_when(self, text: str, now: float | None = None) -> float: ...
    def make_filter(self, **kwargs: object) -> Callable[[Document], bool]: ...


class GatewayHandler(BaseHTTPRequestHandler):
    def answer(
        self, status: int, body: object = None, headers: dict[str, str] | None = None, ctype: str = "application/json"
    ) -> None:
        raise NotImplementedError

    def refuse(self, status: int, message: str, headers: dict[str, str] | None = None) -> None:
        raise NotImplementedError

    def allowed(self) -> str | None:
        raise NotImplementedError

    def send_file(self, target: str) -> None:
        raise NotImplementedError


class GatewayAPI(Protocol):
    def load_keys(self, environ: Mapping[str, str]) -> dict[str, str]: ...
    def parse_listen(self, text: str) -> tuple[str, int]: ...
    def Gateway(self, keys: dict[str, str], keys_file: str | None = None) -> object: ...
    def make_handler(self, gw: object) -> type[GatewayHandler]: ...


def import_pcctl(name: str, root: str) -> ModuleType:
    if sys.path[0:1] != [root]:
        sys.path.insert(0, root)
    return importlib.import_module("pcctl." + name)


def gateway(root: str) -> GatewayAPI:
    return cast(GatewayAPI, import_pcctl("gateway", root))


def journal(root: str) -> JournalAPI:
    return cast(JournalAPI, import_pcctl("journal", root))


class RecorderConnection(Protocol):
    def call(self, method: str, **params: object) -> Document: ...


class ClientAPI(Protocol):
    DaemonError: type[Exception]
    DaemonUnavailable: type[Exception]

    def Client(self, name: str, autostart: bool, timeout: float) -> RecorderConnection: ...


def recorder_client(root: str) -> ClientAPI:
    return cast(ClientAPI, import_pcctl("client", root))


def redactor(root: str) -> Callable[[str], str]:
    try:
        return cast(Callable[[str], str], import_pcctl("activity", root).redact)
    except Exception:  # the trail matters more than blanking secrets in it
        return str
