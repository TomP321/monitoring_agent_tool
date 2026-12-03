"""Clipboard ownership and file-descriptor transfers."""

from __future__ import annotations

import contextlib
import os
import select
import threading
import time
from importlib import import_module
from typing import TYPE_CHECKING, Any, cast

from .models import (
    IMAGE_MIMES,
    TEXT_MIMES,
    Clipboard,
    DesktopError,
    Session,
    Wire,
)

if TYPE_CHECKING:
    from .state import Desktop


def on_selection_owner(
    desktop: Desktop,
    unused_connection: object,
    unused_sender: object,
    unused_path: object,
    unused_interface: object,
    unused_signal: object,
    params: Any,  # noqa: ANN401 - PyGObject boundary
) -> None:
    """Update selection ownership from the compositor signal."""
    opts = params.unpack()[0]
    mimes = opts.get("mime-types") or []
    if isinstance(mimes, tuple):
        mimes = mimes[0] if mimes else []
    desktop.sel_mimes = list(mimes)
    desktop.sel_owner_is_us = bool(opts.get("session-is-owner"))
    if not desktop.sel_owner_is_us:
        desktop.own_clip = None
    desktop.sel_evt.set()


def on_selection_transfer(
    desktop: Desktop,
    unused_connection: object,
    unused_sender: object,
    unused_path: object,
    unused_interface: object,
    unused_signal: object,
    params: Any,  # noqa: ANN401 - PyGObject boundary
) -> None:
    """Start the worker for a requested clipboard transfer."""
    mime, serial = params.unpack()
    clip = desktop.own_clip
    threading.Thread(target=desktop.serve_transfer, args=(mime, serial, clip), daemon=True).start()


def serve_transfer(desktop: Desktop, mime: str, serial: int, clip: Clipboard | None) -> None:
    """Write selection bytes and acknowledge completion."""
    GLib = import_module("gi.repository.GLib")
    ok = False
    try:
        unused_response, fds = desktop.remote_call("SelectionWrite", GLib.Variant("(u)", (serial,)), fds=True)
        if fds:
            fd = fds[0]
            try:
                if clip is not None:
                    view = memoryview(clip[0])
                    while view:
                        view = view[os.write(fd, view[:65536]) :]
                    ok = True
            finally:
                os.close(fd)
                for extra in fds[1:]:
                    os.close(extra)
    except Exception as e:
        desktop.log(f"clipboard transfer failed: {e}")
    with contextlib.suppress(Exception):
        desktop.remote_call("SelectionWriteDone", GLib.Variant("(ub)", (serial, ok)))
    desktop.transfer_evt.set()


def set_selection(desktop: Desktop, mimes: list[str]) -> None:
    """Advertise the supplied clipboard MIME types."""
    GLib = import_module("gi.repository.GLib")
    desktop.remote_call("SetSelection", GLib.Variant("(a{sv})", ({"mime-types": GLib.Variant("as", mimes)},)))


def clipboard_set(desktop: Desktop, text: str) -> int:
    """Make the session own a UTF-8 clipboard selection."""
    desktop.ensure_open()
    if not cast(Session, desktop.sess).clipboard:
        raise DesktopError("clipboard integration is unavailable")
    data = text.encode("utf-8")
    desktop.own_clip = (data, list(TEXT_MIMES))
    desktop.own_clip_since = time.monotonic()
    desktop.sel_owner_is_us = True
    desktop.set_selection(desktop.own_clip[1])
    desktop.last_used = time.monotonic()
    return len(data)


def clipboard_get(desktop: Desktop, want_image: bool = True) -> Wire:  # noqa: FBT001, FBT002 - retain positional signature
    """Read the current text or image selection."""
    GLib = import_module("gi.repository.GLib")
    fresh = desktop.sess is None
    desktop.ensure_open()
    if not cast(Session, desktop.sess).clipboard:
        raise DesktopError("clipboard integration is unavailable")
    if fresh:
        desktop.sel_evt.wait(0.4)  # the current owner is announced right after the session starts
    if desktop.sel_owner_is_us and desktop.own_clip is not None:
        return {"text": desktop.own_clip[0].decode("utf-8", "replace"), "mimes": desktop.own_clip[1]}
    mimes = list(desktop.sel_mimes)
    mime = next((t for t in TEXT_MIMES if t in mimes), None)
    is_text = mime is not None
    if mime is None and want_image:
        mime = next((t for t in IMAGE_MIMES if t in mimes), None)
    if mime is None:
        return {"mimes": mimes}
    unused_response, fds = desktop.remote_call("SelectionRead", GLib.Variant("(s)", (mime,)), fds=True)
    if not fds:
        return {"mimes": mimes}
    fd = fds[0]
    chunks, total, deadline = [], 0, time.monotonic() + 4
    try:
        while total < 32 * 1024 * 1024:
            left = deadline - time.monotonic()
            if left <= 0 or not select.select([fd], [], [], left)[0]:
                break
            chunk = os.read(fd, 1 << 16)
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
    finally:
        for f in fds:
            os.close(f)
    data = b"".join(chunks)
    if is_text:
        return {"text": data.decode("utf-8", "replace"), "mimes": mimes}
    return {"image": data, "mime": mime, "mimes": mimes}
