"""Synchronous compositor D-Bus requests."""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING, Any

from .models import (
    RD,
    RS,
    DesktopError,
)

type DbusResult = Any

if TYPE_CHECKING:
    from .state import Desktop


def call(
    desktop: Desktop,
    dest: str,
    path: str,
    iface: str,
    method: str,
    args: object = None,
    timeout: int = 5000,
    fds: bool = False,  # noqa: FBT001, FBT002 - retain positional signature
) -> DbusResult:
    """Send one synchronous compositor request."""
    Gio = import_module("gi.repository.Gio")
    res, fdl = desktop.bus.call_with_unix_fd_list_sync(
        dest,
        path,
        iface,
        method,
        args,
        None,
        Gio.DBusCallFlags.NONE,
        timeout,
        Gio.UnixFDList.new() if fds else None,
        None,
    )
    if fds:
        return res, (fdl.steal_fds() if fdl is not None else [])
    return res


def remote_call(desktop: Desktop, method: str, args: object = None, **kw: Any) -> Any:  # noqa: ANN401 - PyGObject boundary
    """Send a request to the active remote desktop session."""
    s = desktop.sess
    if s is None:
        raise DesktopError("session is not open")
    return desktop.call(RD, s.rd, RS, method, args, **kw)


def gsettings(schema: str) -> Any:  # noqa: ANN401 - PyGObject boundary
    """Return settings when the schema is installed."""
    Gio = import_module("gi.repository.Gio")
    source = Gio.SettingsSchemaSource.get_default()
    if source is None or source.lookup(schema, True) is None:  # noqa: FBT003 - PyGObject boundary
        return None
    return Gio.Settings.new(schema)
