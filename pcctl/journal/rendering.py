"""Render individual journal operations."""

import json
import sys
import time
from collections.abc import Iterable
from typing import TextIO

from .common import COLORS, Detail, Entry, clip, short_path, who


def quote(text: object) -> str:
    """Quote a text value as JSON."""
    return json.dumps(str(text), ensure_ascii=False)


def xy(d: Detail, a: str = "x", b: str = "y") -> str:
    """Format a coordinate pair."""
    return f"{d.get(a)},{d.get(b)}"


def monitor_suffix(d: Detail) -> str:
    """Name a non-primary monitor."""
    return f" on monitor {d['monitor']}" if d.get("monitor") not in (None, 0) else ""


def text_detail(d: Detail) -> str:
    """Format captured text or its length."""
    if "text" in d:
        return quote(d["text"]) + (f" ({d['chars']} chars)" if d.get("chars", 0) > len(d["text"]) else "")
    return f"{d.get('chars', '?')} chars (text not recorded)"


def describe(e: Entry) -> str:
    """What happened, in a few words."""
    op = e.get("op")
    detail = e.get("d")
    d: Detail = detail if isinstance(detail, dict) else {}
    mods = f" holding {d['mods']}" if d.get("mods") else ""
    if op == "click":
        name = {2: "double-click", 3: "triple-click"}.get(d.get("count") or 0, "click")
        button = "" if d.get("button", "left") == "left" else f"{d['button']} "
        return f"{button}{name} at {xy(d)}{monitor_suffix(d)}{mods}"
    if op == "move":
        glide = f" (gliding for {d['glide_ms']} ms)" if d.get("glide_ms") else ""
        return f"move pointer to {xy(d)}{monitor_suffix(d)}{glide}"
    if op == "drag":
        button = "" if d.get("button", "left") == "left" else f" with {d['button']} button"
        a, b = d.get("from") or ["?", "?"], d.get("to") or ["?", "?"]
        return f"drag {a[0]},{a[1]} → {b[0]},{b[1]}{monitor_suffix(d)}{button}{mods}"
    if op == "scroll":
        dx, dy = d.get("dx") or 0, d.get("dy") or 0
        parts = [
            f"{name} {abs(n)}"
            for n, name in ((dy, "down" if dy > 0 else "up"), (dx, "right" if dx > 0 else "left"))
            if n
        ]
        at = f" at {xy(d)}{monitor_suffix(d)}" if d.get("x") is not None else ""
        return f"scroll {' '.join(parts) or '0'}{at}{mods}"
    if op == "key":
        return f"key {d.get('keys')}" + (f" ×{d['repeat']}" if (d.get("repeat") or 1) > 1 else "")
    if op == "type":
        pasted = d.get("pasted") or 0
        how = (
            ""
            if not pasted
            else (
                " via clipboard paste"
                if pasted >= (d.get("chars") or 0)
                else f" ({pasted} of the characters via clipboard paste)"
            )
        )
        return f"type {text_detail(d)}{how}"
    if op in ("keydown", "keyup"):
        return f"{op} {d.get('key')}"
    if op in ("mousedown", "mouseup"):
        return f"{op} {d.get('button')}"
    if op == "release_all":
        return "release every held key and button"
    if op == "screenshot":
        size = d.get("size") or []
        s = f"screenshot monitor {d.get('monitor') if d.get('monitor') is not None else 0}"
        if d.get("region"):
            x, y, w, h = d["region"]
            s += f" region {x},{y} {w}×{h}"
        if len(size) == 2 and size[0]:
            s += f" → {size[0]}×{size[1]} px"
        return s + (f" saved to {d['path']}" if d.get("path") else "")
    if op == "clipboard_get":
        kind = d.get("kind")
        if kind == "text":
            return f"read clipboard (text, {d.get('chars')} chars)"
        if kind == "empty":
            return "read clipboard (empty)"
        return f"read clipboard ({kind}, {d.get('bytes')} bytes)" if kind else "read clipboard"
    if op == "clipboard_set":
        return f"set clipboard {text_detail(d)}"
    if op == "windows":
        n = f" ({d['count']} open)" if d.get("count") is not None else ""
        return ("list windows" if d.get("action") != "state" else "read shell state") + n
    if op == "window":
        target = (
            quote(d["title"])
            if d.get("title")
            else (f"matching {quote(d['match'])}" if d.get("match") else f"id {d.get('id')}")
        )
        app = f" [{d['app']}]" if d.get("app") else ""
        geo = " ".join(f"{k}={d[k]}" for k in ("x", "y", "width", "height") if k in d)
        return (
            f"window {d.get('action')}: {target}{app}"
            + (f" {geo}" if geo else "")
            + (" (not applied)" if d.get("applied") is False else "")
        )
    if op == "record":
        where = f" → {d['path']}" if d.get("path") else ""
        if d.get("action") == "start":
            size = d.get("size") or []
            bits = (
                ([f"{size[0]}×{size[1]}"] if len(size) == 2 and size[0] else [])
                + ([f"{d['fps']} fps"] if d.get("fps") else [])
                + ([d["codec"]] if d.get("codec") else [])
                + ([f"up to {d['limit_s']:g} s"] if d.get("limit_s") else [])
            )
            mon = f" monitor {d['monitor']}" if d.get("monitor") is not None else ""
            return f"start recording{mon}" + (f" ({', '.join(bits)})" if bits else "") + where
        s = "stop recording" + (f" {d['id']}" if d.get("id") else "")
        if d.get("seconds") is not None:
            s += f": {d['seconds']:g} s, {d.get('frames', '?')} frames, {(d.get('bytes') or 0) / 1e6:.1f} MB"
        why = f" ({d['reason']})" if d.get("reason") not in (None, "requested") else ""
        return s + where + why
    if op == "session":
        return f"desktop session {d.get('action')}"
    if op == "shutdown":
        return "daemon shutdown requested"
    if op == "actions":
        return f"input request of {d.get('steps', '?')} step(s)"
    if op == "shell":
        cmd = str(d.get("cmd") if d.get("cmd") is not None else f"({d.get('chars', '?')} chars, text not recorded)")
        first, unused_separator, rest = cmd.strip().partition("\n")
        more = f" …(+{rest.count(chr(10)) + 1} lines)" if rest.strip() else ""
        tail = "".join(
            [
                " [background]" if d.get("bg") else "",
                f" (exit {d['exit']})" if d.get("exit") not in (None, 0) else "",
                " (interrupted)" if d.get("interrupted") else "",
            ]
        )
        return f"$ {clip(first, 300)}{more}{tail}"
    if op == "edit":
        kind = d.get("kind") or "edit"
        delta = ""
        if d.get("add") or d.get("del"):
            delta = f" (+{d.get('add') or 0} −{d.get('del') or 0})"
        to = f" → {short_path(d['to'])}" if d.get("to") else ""
        return f"{kind} {short_path(d.get('path')) or '?'}{to}{delta}"
    if op == "read":
        return f"read {short_path(d.get('path')) or '?'}"
    if op == "search":
        where = f" in {short_path(d['path'])}" if d.get("path") else ""
        return f"search {quote(clip(d.get('pattern') or '', 120))}{where}"
    if op == "web":
        return (
            f"web fetch {clip(d['url'], 200)}"
            if d.get("url")
            else f"web search {quote(clip(d.get('query') or '', 160))}"
        )
    if op == "subagent":
        return f"subagent {d.get('type') or ''}".rstrip() + (
            f": {quote(clip(d['desc'], 120))}" if d.get("desc") else ""
        )
    if op == "tool":
        return f"tool {d.get('name') or '?'}" + (f" {clip(d['arg'], 160)}" if d.get("arg") else "")
    if op == "prompt":
        return ("automatic prompt " if d.get("auto") else "prompt ") + (
            quote(clip(" ".join(str(d["text"]).split()), 200)) if d.get("text") else f"({d.get('chars', '?')} chars)"
        )
    if op == "turn_end":
        return "turn finished" + (f": {quote(clip(' '.join(str(d['text']).split()), 160))}" if d.get("text") else "")
    if op == "session_start":
        bits = [str(d[k]) for k in ("source", "model") if d.get(k)]
        return "session started" + (f" ({', '.join(bits)})" if bits else "")
    if op == "session_end":
        return "session ended" + (f" ({d['reason']})" if d.get("reason") else "")
    if op == "waiting":
        return "waiting for the user" + (f": {clip(d['message'], 200)}" if d.get("message") else "")
    return f"{op} {json.dumps(d, ensure_ascii=False) if d else ''}".rstrip()


def format_entry(e: Entry, *, color: bool = False, date: bool = False) -> str:
    """Format one journal line."""

    def paint(code: str, text: str) -> str:
        return f"\033[{code}m{text}\033[0m" if color else text

    stamp = time.strftime("%Y-%m-%d %H:%M:%S" if date else "%H:%M:%S", time.localtime(e.get("t", 0)))
    kind = str(e.get("agent") or "manual")
    line = f"{paint('2', stamp)}  {paint(COLORS.get(kind, COLORS['other']), who(e).ljust(13))}  {describe(e)}"
    focus = e.get("focus")
    if isinstance(focus, dict) and (focus.get("title") or focus.get("app")):
        label = " — ".join(x for x in (focus.get("app"), clip(focus.get("title") or "", 60)) if x)
        line += paint("2", f"  · {label}")
    if e.get("err"):
        line += paint("1;31", f"  ✗ {clip(e['err'], 160)}")
    return line


def print_entries(
    entries: Iterable[Entry], out: TextIO | None = None, *, color: bool = False, state: dict[str, str] | None = None
) -> None:
    """Print entries with a header line whenever the day changes. `state` carries the last day across calls."""
    out = out or sys.stdout
    state = state if state is not None else {}
    for e in entries:
        day = time.strftime("%Y-%m-%d %A", time.localtime(e.get("t", 0)))
        if day != state.get("day"):
            state["day"] = day
            out.write((f"\033[1m── {day} ──\033[0m" if color else f"── {day} ──") + "\n")
        out.write(format_entry(e, color=color) + "\n")
    out.flush()
