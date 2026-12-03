"""Keyboard shortcuts and layout-aware text delivery."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, cast

from .. import keys as K
from .models import (
    DesktopError,
    Session,
    Wire,
)

if TYPE_CHECKING:
    from .state import Desktop


def key(desktop: Desktop, keys: str, repeat: int = 1, hold_ms: float = 0) -> None:
    """Send a sequence of keyboard shortcuts."""
    seq = K.parse_sequence(keys)
    delay = max(desktop.cfg["key_delay_ms"], 1) / 1000

    def go() -> None:
        for unused_index in range(max(1, int(repeat))):
            for mods, (unused_key_name, ks) in seq:
                try:
                    for unused_modifier_name, mks in mods:
                        desktop.keysym_event(mks, state=True)
                        time.sleep(delay)
                    desktop.keysym_event(ks, state=True)
                    time.sleep(max(delay, hold_ms / 1000))
                    desktop.keysym_event(ks, state=False)
                finally:
                    for unused_modifier_name, mks in reversed(mods):
                        desktop.keysym_event(mks, state=False)
                time.sleep(delay * 2)

    desktop.guarded(go)


def typable(desktop: Desktop, ch: str) -> int | None:
    """Determine whether the current layout can type a character."""
    ks = K.char_keysym(ch)
    if ch in "\n\r\t":
        return ks
    if desktop.keymap_fn is None:
        return ks if ord(ch) < 0x100 else None
    groups = desktop.keymap_fn(ks)
    if groups is None:
        return ks if ord(ch) < 0x100 else None
    cur = desktop.group_fn() if desktop.group_fn else 0
    if cur is None:
        # Unknown active layout: trust only keysyms available in every group.
        n = desktop.group_count_fn() if desktop.group_count_fn else 1
        return ks if all(g in groups for g in range(n)) else None
    return ks if cur in groups else None


def type_text(
    desktop: Desktop,
    text: str,
    delay_ms: float | None = None,
    paste: bool = False,  # noqa: FBT001, FBT002 - retain positional signature
    paste_keys: str = "ctrl+v",
) -> Wire:
    """Deliver text through key events and clipboard paste as needed."""
    delay = (desktop.cfg["key_delay_ms"] if delay_ms is None else delay_ms) / 1000
    stats = {"typed": 0, "pasted": 0}
    segments: list[tuple[bool, int | str]]
    if paste:
        segments = [(False, text)] if text else []
    else:
        segments = []
        for ch in text.replace("\r\n", "\n"):
            ks = desktop.typable(ch)
            if ks is None:
                if segments and segments[-1][0] is False:
                    segments[-1] = (False, cast(str, segments[-1][1]) + ch)
                else:
                    segments.append((False, ch))
            else:
                segments.append((True, ks))

    def go() -> None:
        for typable, val in segments:
            if typable:
                desktop.keysym_event(cast(int, val), state=True)
                time.sleep(delay)
                desktop.keysym_event(cast(int, val), state=False)
                time.sleep(delay)
                stats["typed"] += 1
            else:
                desktop.paste_text(cast(str, val), paste_keys)
                stats["pasted"] += len(cast(str, val))

    desktop.guarded(go)
    return stats


def paste_text(desktop: Desktop, text: str, paste_keys: str) -> None:
    """Set the selection and send the configured paste shortcut."""
    if not cast(Session, desktop.sess).clipboard:
        raise DesktopError("cannot paste: clipboard integration is unavailable in this session")
    desktop.clipboard_set(text)
    desktop.transfer_evt.clear()
    time.sleep(0.06)
    mods, (unused_name, ks) = K.parse_combo(paste_keys)
    try:
        for unused_modifier_name, mks in mods:
            desktop.keysym_event(mks, state=True)
        time.sleep(0.01)
        desktop.keysym_event(ks, state=True)
        time.sleep(0.02)
        desktop.keysym_event(ks, state=False)
    finally:
        for unused_modifier_name, mks in reversed(mods):
            desktop.keysym_event(mks, state=False)
    if not desktop.transfer_evt.wait(1.5):
        desktop.log("paste: the focused application did not request the clipboard")
    time.sleep(0.12)
