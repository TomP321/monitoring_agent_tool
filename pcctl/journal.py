"""Activity journal: a durable record of what AI agents did on this PC.

Two sources feed it. Every request for the screen, the pointer, the keyboard, the clipboard or the windows
goes through the daemon, whoever asks (the MCP server of Claude Code or Codex, the `pcctl` command, a script).
Everything else an agent does (shell commands, file edits, reads, searches, web access, the prompts it gets
and the end of its turns) is reported by its hooks (see activity.py). The daemon appends one JSON line per
operation to `~/.local/state/pcctl/activity.jsonl`; `pcctl log` reads them back, filters them, follows them
live and summarises them per agent session.

One line looks like this (`err` only when the operation failed, `focus` = focused window, when known):

  {"t": 1795889555.12, "time": "2026-11-28 19:12:35", "agent": "codex", "key": "codex:118388",
   "cwd": "/home/me/project", "client": "mcp:codex-mcp-client:118390", "pid": 118390, "req": 12,
   "op": "click", "d": {"monitor": 0, "x": 639, "y": 360, "button": "left", "count": 1}, "ms": 48,
   "focus": {"title": "New Tab - Google Chrome", "app": "Google-chrome"}}

Standard library only, no daemon needed to read.
"""

import json
import os
import re
import sys
import threading
import time
from collections import Counter

from . import config

FILE = os.path.join(config.STATE_DIR, "activity.jsonl")

# Operations that only look, as opposed to those that change something.
OBSERVE_OPS = ("screenshot", "clipboard_get", "windows", "read", "search", "web")
# What happens to an agent rather than what it does: prompts, end of turns, sessions, waiting for the user.
LIFECYCLE_OPS = ("prompt", "turn_end", "session_start", "session_end", "waiting")
# Reported by the agents' hooks (activity.py); everything else is desktop use seen by the daemon.
HOOK_OPS = ("shell", "edit", "read", "search", "web", "subagent", "tool") + LIFECYCLE_OPS
CATEGORIES = ("desktop", "shell", "file", "look", "agent", "other")
# Input that goes to the focused window: the journal names the window focused *before* the step.
KEYBOARD_OPS = ("key", "type", "keydown", "keyup")
# Pointer input: the window focused *after* the step is the one that received it (a click focuses its target).
POINTER_OPS = ("click", "drag", "scroll", "mousedown", "mouseup")
TEXT_LIMIT = 500  # characters of typed / clipboard text kept per entry


# ---------------------------------------------------------------------------------------------- writing
class Journal:
    def __init__(self, cfg, path=None, warn=None):
        self.enabled = bool(cfg.get("journal", True))
        self.text = bool(cfg.get("journal_text", True))
        try:
            self.max_bytes = int(max(0.01, float(cfg.get("journal_max_mb") or 5)) * 1_000_000)
            self.keep = max(0, int(cfg.get("journal_keep", 4)))
        except (TypeError, ValueError):
            self.max_bytes, self.keep = 5_000_000, 4
        self.path = path or FILE
        self.warn = warn or (lambda msg: None)
        self.lock = threading.Lock()
        self.failing = False

    def write(self, entry):
        """Append one entry. Never raises: a full disk must not stop the tool (the daemon log says so once)."""
        if not self.enabled:
            return
        try:
            line = json.dumps(entry, ensure_ascii=False, separators=(",", ":"), default=str) + "\n"
            with self.lock:
                self._rotate(len(line.encode("utf-8", "replace")))
                fd = os.open(self.path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
                with os.fdopen(fd, "a", encoding="utf-8", errors="replace") as f:
                    f.write(line)
            self.failing = False
        except Exception as e:
            if not self.failing:
                self.failing = True
                self.warn(f"activity journal: cannot write {self.path}: {e!r} (operations are not being recorded)")

    def _rotate(self, incoming):
        try:
            if os.path.getsize(self.path) + incoming <= self.max_bytes:
                return
        except OSError:
            return
        if self.keep == 0:
            os.unlink(self.path)
            return
        for i in range(self.keep, 0, -1):
            src = self.path if i == 1 else f"{self.path}.{i - 1}"
            if os.path.exists(src):
                os.replace(src, f"{self.path}.{i}")


def clip(text, limit=TEXT_LIMIT):
    text = str(text)
    return text if len(text) <= limit else text[:limit] + "…"


def category(e):
    """Broad kind of an entry, for filters and counters: `desktop` (acted on the screen, input, clipboard,
    windows), `shell` (ran a command), `file` (changed a file), `look` (only observed: screenshot, read,
    search, web), `agent` (prompt, end of turn, session, waiting), `other` (other tools, subagents)."""
    op = e.get("op") if isinstance(e, dict) else e
    if op in OBSERVE_OPS:
        return "look"
    if op == "shell":
        return "shell"
    if op == "edit":
        return "file"
    if op in LIFECYCLE_OPS:
        return "agent"
    if op in HOOK_OPS:
        return "other"
    return "desktop"


def short_path(path, home=None):
    path = str(path or "")
    home = home or os.path.expanduser("~")
    return "~" + path[len(home) :] if path == home or path.startswith(home + "/") else path


def window_brief(win):
    """The two things worth remembering about a window: its title and its application."""
    if not isinstance(win, dict):
        return None
    out = {
        "title": clip(win.get("title") or "", 120),
        "app": win.get("wm_class") or win.get("app_id") or win.get("wm_class_instance") or "",
    }
    return out if out["title"] or out["app"] else None


def request_entry(method, params, result, text=True):
    """(op, detail, focus) for a daemon request other than input steps, or None when it is not journal
    material (status, telemetry, hooks). `result` is None when the request failed."""
    p, r = params or {}, result if isinstance(result, dict) else {}
    if method == "screenshot":
        d = {"monitor": r.get("monitor", p.get("monitor"))}
        region, full = r.get("region") or p.get("region"), r.get("monitor_size")
        if region and (not full or list(region) != [0, 0] + list(full)):
            d["region"] = [round(float(v)) for v in region]
        if r:
            d.update(size=[r.get("width"), r.get("height")], bytes=r.get("bytes"))
        if p.get("path"):
            d["path"] = p["path"]
        return "screenshot", d, window_brief((r.get("shell") or {}).get("focused"))
    if method == "clipboard_get":
        if "text" in r:
            d = {"kind": "text", "chars": len(r["text"])}
        elif "image" in r:
            d = {"kind": r.get("mime") or "image", "bytes": len(r["image"]) * 3 // 4}
        else:
            d = {"kind": "empty"} if result is not None else {}
        return "clipboard_get", d, None
    if method == "clipboard_set":
        value = str(p.get("text", ""))
        d = {"chars": len(value)}
        if text:
            d["text"] = clip(value)
        return "clipboard_set", d, None
    if method == "windows":
        action = p.get("action") or "list"
        if action in ("list", "state"):
            d = {"action": action}
            if isinstance(r.get("windows"), list):
                d["count"] = len(r["windows"])
            return "windows", d, None
        d = {"action": action}
        d.update({k: p[k] for k in ("id", "match", "state") if p.get(k) is not None})
        d.update({k: p[k] for k in ("x", "y", "width", "height") if p.get(k) not in (None, -1)})
        win = r.get("window") if isinstance(r.get("window"), dict) else None
        if win:
            d["id"] = win.get("id", d.get("id"))
            d.update(window_brief(win) or {})
        if result is not None and not r.get("ok"):
            d["applied"] = False
        return "window", d, None
    if method == "record":
        # A recording that ends is written by the daemon when the file is closed (it may also end by itself):
        # here only its start, and a stop that could not be carried out.
        action = p.get("action") or "status"
        if action == "start":
            d = {"action": "start"}
            if r:
                d.update(
                    id=r.get("id"),
                    monitor=r.get("monitor"),
                    size=[r.get("width"), r.get("height")],
                    fps=r.get("fps"),
                    limit_s=r.get("limit_s"),
                    path=r.get("path"),
                )
                if r.get("codec"):
                    d["codec"] = r["codec"]
            else:
                d.update({k: p[k] for k in ("monitor", "path") if p.get(k) is not None})
            return "record", d, None
        if action == "stop" and result is None:
            return "record", {"action": "stop", **({"id": p["id"]} if p.get("id") else {})}, None
        return None
    if method == "session" and p.get("action") in ("open", "close", "release"):
        return "session", {"action": p["action"]}, None
    if method == "shutdown":
        return "shutdown", {}, None
    return None


# ---------------------------------------------------------------------------------------------- reading
def files(path=None):
    """Journal files, oldest first."""
    path = path or FILE
    old = []
    for name in os.listdir(os.path.dirname(path)) if os.path.isdir(os.path.dirname(path)) else []:
        m = re.fullmatch(re.escape(os.path.basename(path)) + r"\.(\d+)", name)
        if m:
            old.append((int(m.group(1)), os.path.join(os.path.dirname(path), name)))
    out = [p for _, p in sorted(old, reverse=True)]
    if os.path.exists(path):
        out.append(path)
    return out


def parse_line(line):
    try:
        e = json.loads(line)
    except ValueError:
        return None
    return e if isinstance(e, dict) and "op" in e and isinstance(e.get("t"), (int, float)) else None


def read_file(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return [e for e in map(parse_line, f) if e is not None]
    except OSError:
        return []


def collect(keep=None, limit=0, since=None, path=None):
    """Entries accepted by `keep`, oldest first; with `limit`, only the newest `limit` of them. Files that
    cannot hold anything newer than `since` are not opened."""
    out = []
    for name in reversed(files(path)):
        try:
            if since is not None and os.path.getmtime(name) < since:
                break
        except OSError:
            continue
        out[0:0] = [e for e in read_file(name) if keep is None or keep(e)]
        if limit and len(out) >= limit:
            break
    return out[-limit:] if limit else out


def follow(path=None, poll=0.3):
    """Yield entries appended from now on, forever (survives rotation and a journal that does not exist yet)."""
    path = path or FILE
    f, buf = None, ""
    try:
        if os.path.exists(path):
            f = open(path, encoding="utf-8", errors="replace")
            f.seek(0, os.SEEK_END)
        while True:
            if f is None:
                if os.path.exists(path):
                    f, buf = open(path, encoding="utf-8", errors="replace"), ""
                else:
                    time.sleep(poll)
                    continue
            chunk = f.read()
            if chunk:
                buf += chunk
                *lines, buf = buf.split("\n")
                for line in lines:
                    e = parse_line(line)
                    if e is not None:
                        yield e
                continue
            try:
                rotated = os.stat(path).st_ino != os.fstat(f.fileno()).st_ino
            except OSError:
                rotated = True
            if rotated:  # the file we hold was renamed away: start on the new one
                f.close()
                f = None
                continue
            time.sleep(poll)
    finally:
        if f is not None:
            f.close()


class Tailer:
    """Non-blocking counterpart of `follow` for programs with their own main loop: `poll()` returns the
    entries appended since the previous call (none the first time: it starts at the end of the file)."""

    def __init__(self, path=None, from_start=False):
        self.path = path or FILE
        self.f, self.buf, self.from_start = None, "", from_start
        self._open(first=True)

    def _open(self, first=False):
        try:
            self.f, self.buf = open(self.path, encoding="utf-8", errors="replace"), ""
            if first and not self.from_start:
                self.f.seek(0, os.SEEK_END)
        except OSError:
            self.f = None

    def poll(self):
        out = []
        for _ in range(2):  # at most: finish the old file, then read the one that replaced it
            if self.f is None:
                self._open()
                if self.f is None:
                    return out
            chunk = self.f.read()
            if chunk:
                self.buf += chunk
                *lines, self.buf = self.buf.split("\n")
                out.extend(e for e in map(parse_line, lines) if e is not None)
            try:
                rotated = os.stat(self.path).st_ino != os.fstat(self.f.fileno()).st_ino
            except OSError:
                rotated = True
            if not rotated:
                break
            self.f.close()
            self.f = None
        return out

    def close(self):
        if self.f is not None:
            self.f.close()
            self.f = None


# ---------------------------------------------------------------------------------------------- filtering
_SPAN = re.compile(r"(\d+(?:\.\d+)?)\s*(s|sec|m|min|h|d|w)")
_UNITS = {"s": 1, "sec": 1, "m": 60, "min": 60, "h": 3600, "d": 86400, "w": 604800}


def parse_when(text, now=None):
    """A point in time from `30m` / `2h` / `3d` (ago), `today`, `yesterday`, `HH:MM` (today),
    `YYYY-MM-DD` or `YYYY-MM-DD HH:MM[:SS]` (local time). Returns epoch seconds; ValueError otherwise."""
    now = time.time() if now is None else now
    s = str(text).strip().lower()
    m = _SPAN.fullmatch(s)
    if m:
        return now - float(m.group(1)) * _UNITS[m.group(2)]
    midnight = time.mktime(time.localtime(now)[:3] + (0, 0, 0, 0, 0, -1))
    if s == "today":
        return midnight
    if s == "yesterday":
        return time.mktime(time.localtime(midnight - 43200)[:3] + (0, 0, 0, 0, 0, -1))
    for fmt in ("%H:%M", "%H:%M:%S"):
        try:
            t = time.strptime(s, fmt)
        except ValueError:
            continue
        return time.mktime(time.localtime(now)[:3] + (t.tm_hour, t.tm_min, t.tm_sec, 0, 0, -1))
    for fmt in ("%Y-%m-%d", "%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dt%H:%M", "%Y-%m-%dt%H:%M:%S"):
        try:
            t = time.strptime(s, fmt)
        except ValueError:
            continue
        return time.mktime(t[:6] + (0, 0, -1))
    raise ValueError(
        f"cannot read {text!r} as a time: use 30m, 2h, 3d, today, yesterday, 16:30, 2026-11-28 or '2026-11-28 16:30'"
    )


def who(e):
    """Short label of who did it: the agent key (`claude:4821`), or `manual` for a command nobody's agent ran."""
    return str(e.get("key") or e.get("agent") or "manual")


def make_filter(agent=None, ops=None, acts=False, errors=False, grep=None, since=None, until=None, kinds=None):
    agent = agent.lower() if agent else None
    kinds = {k.strip().lower() for k in kinds.split(",") if k.strip()} if isinstance(kinds, str) else set(kinds or ())
    ops = {o.strip().lower() for o in ops.split(",") if o.strip()} if isinstance(ops, str) else set(ops or ())
    grep = grep.lower() if grep else None

    def keep(e):
        if since is not None and e["t"] < since:
            return False
        if until is not None and e["t"] > until:
            return False
        if agent and agent not in (str(e.get("agent") or "manual").lower(), who(e).lower()):
            return False
        if ops and str(e.get("op")).lower() not in ops:
            return False
        if acts and (e.get("op") in OBSERVE_OPS or e.get("op") in LIFECYCLE_OPS):
            return False
        if kinds and category(e) not in kinds:
            return False
        if errors and not e.get("err"):
            return False
        if grep and grep not in format_entry(e, date=True).lower():
            return False
        return True

    return keep


# ---------------------------------------------------------------------------------------------- rendering
def _quote(text):
    return json.dumps(str(text), ensure_ascii=False)


def _xy(d, a="x", b="y"):
    return f"{d.get(a)},{d.get(b)}"


def _mon(d):
    return f" on monitor {d['monitor']}" if d.get("monitor") not in (None, 0) else ""


def _text(d):
    if "text" in d:
        return _quote(d["text"]) + (f" ({d['chars']} chars)" if d.get("chars", 0) > len(d["text"]) else "")
    return f"{d.get('chars', '?')} chars (text not recorded)"


def describe(e):
    """What happened, in a few words."""
    op, d = e.get("op"), e.get("d") if isinstance(e.get("d"), dict) else {}
    mods = f" holding {d['mods']}" if d.get("mods") else ""
    if op == "click":
        name = {2: "double-click", 3: "triple-click"}.get(d.get("count"), "click")
        button = "" if d.get("button", "left") == "left" else f"{d['button']} "
        return f"{button}{name} at {_xy(d)}{_mon(d)}{mods}"
    if op == "move":
        glide = f" (gliding for {d['glide_ms']} ms)" if d.get("glide_ms") else ""
        return f"move pointer to {_xy(d)}{_mon(d)}{glide}"
    if op == "drag":
        button = "" if d.get("button", "left") == "left" else f" with {d['button']} button"
        a, b = d.get("from") or ["?", "?"], d.get("to") or ["?", "?"]
        return f"drag {a[0]},{a[1]} → {b[0]},{b[1]}{_mon(d)}{button}{mods}"
    if op == "scroll":
        dx, dy = d.get("dx") or 0, d.get("dy") or 0
        parts = [
            f"{name} {abs(n)}"
            for n, name in ((dy, "down" if dy > 0 else "up"), (dx, "right" if dx > 0 else "left"))
            if n
        ]
        at = f" at {_xy(d)}{_mon(d)}" if d.get("x") is not None else ""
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
        return f"type {_text(d)}{how}"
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
        return f"set clipboard {_text(d)}"
    if op == "windows":
        n = f" ({d['count']} open)" if d.get("count") is not None else ""
        return ("list windows" if d.get("action") != "state" else "read shell state") + n
    if op == "window":
        target = (
            _quote(d["title"])
            if d.get("title")
            else (f"matching {_quote(d['match'])}" if d.get("match") else f"id {d.get('id')}")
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
        first, _, rest = cmd.strip().partition("\n")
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
        return f"search {_quote(clip(d.get('pattern') or '', 120))}{where}"
    if op == "web":
        return (
            f"web fetch {clip(d['url'], 200)}"
            if d.get("url")
            else f"web search {_quote(clip(d.get('query') or '', 160))}"
        )
    if op == "subagent":
        return f"subagent {d.get('type') or ''}".rstrip() + (
            f": {_quote(clip(d['desc'], 120))}" if d.get("desc") else ""
        )
    if op == "tool":
        return f"tool {d.get('name') or '?'}" + (f" {clip(d['arg'], 160)}" if d.get("arg") else "")
    if op == "prompt":
        return ("automatic prompt " if d.get("auto") else "prompt ") + (
            _quote(clip(" ".join(str(d["text"]).split()), 200)) if d.get("text") else f"({d.get('chars', '?')} chars)"
        )
    if op == "turn_end":
        return "turn finished" + (f": {_quote(clip(' '.join(str(d['text']).split()), 160))}" if d.get("text") else "")
    if op == "session_start":
        bits = [str(d[k]) for k in ("source", "model") if d.get(k)]
        return "session started" + (f" ({', '.join(bits)})" if bits else "")
    if op == "session_end":
        return "session ended" + (f" ({d['reason']})" if d.get("reason") else "")
    if op == "waiting":
        return "waiting for the user" + (f": {clip(d['message'], 200)}" if d.get("message") else "")
    return f"{op} {json.dumps(d, ensure_ascii=False) if d else ''}".rstrip()


_COLORS = {"claude": "38;5;209", "codex": "38;5;246", "other": "38;5;75", "manual": "38;5;150"}


def format_entry(e, color=False, date=False):
    paint = (lambda code, s: f"\033[{code}m{s}\033[0m") if color else (lambda code, s: s)
    stamp = time.strftime("%Y-%m-%d %H:%M:%S" if date else "%H:%M:%S", time.localtime(e.get("t", 0)))
    kind = str(e.get("agent") or "manual")
    line = f"{paint('2', stamp)}  {paint(_COLORS.get(kind, _COLORS['other']), who(e).ljust(13))}  {describe(e)}"
    focus = e.get("focus")
    if isinstance(focus, dict) and (focus.get("title") or focus.get("app")):
        label = " — ".join(x for x in (focus.get("app"), clip(focus.get("title") or "", 60)) if x)
        line += paint("2", f"  · {label}")
    if e.get("err"):
        line += paint("1;31", f"  ✗ {clip(e['err'], 160)}")
    return line


def print_entries(entries, out=None, color=False, state=None):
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


# ---------------------------------------------------------------------------------------------- summary
def sessions(entries, gap=900):
    """Group entries into runs of activity by the same agent: a silence longer than `gap` seconds starts a
    new run. Returns dicts ordered by start time."""
    open_runs, done = {}, []
    for e in entries:
        key = who(e)
        run = open_runs.get(key)
        if run is None or e["t"] - run["end"] > gap:
            if run is not None:
                done.append(run)
            run = open_runs[key] = {
                "who": key,
                "agent": e.get("agent") or "manual",
                "cwd": e.get("cwd"),
                "start": e["t"],
                "end": e["t"],
                "ops": Counter(),
                "apps": Counter(),
                "errors": 0,
                "typed": 0,
                "total": 0,
                "prompts": 0,
                "files": Counter(),
            }
        run["end"] = max(run["end"], e["t"] + (e.get("ms") or 0) / 1000)
        run["cwd"] = run["cwd"] or e.get("cwd")
        if e.get("op") in LIFECYCLE_OPS:  # not something the agent did
            run["prompts"] += e.get("op") == "prompt"
            continue
        run["total"] += 1
        run["ops"][str(e.get("op"))] += 1
        if e.get("op") == "edit" and (e.get("d") or {}).get("path"):
            run["files"][e["d"]["path"]] += 1
        if e.get("err"):
            run["errors"] += 1
        if e.get("op") == "type":
            run["typed"] += int((e.get("d") or {}).get("chars") or 0)
        app = (
            (e.get("focus") or {}).get("app") or (e.get("d") or {}).get("app") if e.get("op") != "screenshot" else None
        )
        if app and category(e) == "desktop":
            run["apps"][app] += 1
    return sorted(done + list(open_runs.values()), key=lambda r: r["start"])


def format_summary(entries, color=False, gap=900):
    runs = sessions(entries, gap)
    if not runs:
        return "No operations recorded in this period."
    paint = (lambda code, s: f"\033[{code}m{s}\033[0m") if color else (lambda code, s: s)
    home = os.path.expanduser("~")
    lines = []
    for r in runs:
        day = time.strftime("%Y-%m-%d", time.localtime(r["start"]))
        a, b = (time.strftime("%H:%M:%S", time.localtime(r[k])) for k in ("start", "end"))
        span = r["end"] - r["start"]
        length = f"{span:.0f} s" if span < 120 else f"{span / 60:.0f} min"
        cwd = r["cwd"] or ""
        if cwd == home or cwd.startswith(home + "/"):
            cwd = "~" + cwd[len(home) :]
        lines.append(
            f"{paint('1', f'{day} {a} → {b}')} ({length})  "
            f"{paint(_COLORS.get(r['agent'], _COLORS['other']), r['who'])}" + (f"  in {cwd}" if cwd else "")
        )
        acts = sum(n for op, n in r["ops"].items() if category(op) == "desktop")
        ops = ", ".join(f"{n} {op}" for op, n in r["ops"].most_common())
        failed = paint("1;31", f"   {r['errors']} failed") if r["errors"] else ""
        asked = f", {r['prompts']} prompt(s)" if r["prompts"] else ""
        lines.append(f"  {r['total']} operations ({acts} acting on the desktop){asked}: {ops}{failed}")
        if r["typed"]:
            lines.append(f"  typed {r['typed']} characters")
        if r["files"]:
            names = [short_path(p, home) for p, _ in r["files"].most_common(6)]
            more = f" and {len(r['files']) - 6} more" if len(r["files"]) > 6 else ""
            lines.append(f"  changed {len(r['files'])} file(s): " + ", ".join(names) + more)
        if r["apps"]:
            lines.append("  acted in: " + ", ".join(f"{app} ({n})" for app, n in r["apps"].most_common(8)))
    by_agent = Counter()
    for r in runs:
        by_agent[r["agent"]] += r["total"]
    lines.append("")
    lines.append(
        f"Total: {sum(by_agent.values())} operations in {len(runs)} session(s) — "
        + ", ".join(f"{k} {n}" for k, n in by_agent.most_common())
    )
    return "\n".join(lines)


# ---------------------------------------------------------------------------------------------- command
def main(args):
    """`pcctl log`: reads the files directly, so it also works while the daemon is stopped."""
    if args.path:
        print(FILE)
        return 0
    try:
        since = parse_when(args.since) if args.since else None
        until = parse_when(args.until) if args.until else None
    except ValueError as e:
        print(f"pcctl: {e}", file=sys.stderr)
        return 2
    keep = make_filter(
        agent=args.agent,
        ops=args.op,
        acts=args.acts,
        errors=args.errors,
        grep=args.grep,
        since=since,
        until=until,
        kinds=getattr(args, "kind", None),
    )
    limit = args.lines
    if limit is None:  # a period or a summary means "all of it", a bare `pcctl log` the latest screenful
        limit = 0 if (since is not None or until is not None or args.summary) else 40
    entries = collect(keep, limit=max(0, limit), since=since)
    color = sys.stdout.isatty() and not os.environ.get("NO_COLOR")
    if args.summary:
        print(format_summary(entries, color=color))
        return 0
    emit_state = {}

    def emit(batch):
        if args.json:
            for e in batch:
                sys.stdout.write(json.dumps(e, ensure_ascii=False) + "\n")
            sys.stdout.flush()
        else:
            print_entries(batch, color=color, state=emit_state)

    emit(entries)
    if not args.follow:
        if not entries and not args.json:
            print("No operations recorded" + (" match these filters." if files() else f" yet ({FILE})."))
        return 0
    try:
        for e in follow():
            if keep(e):
                emit([e])
    except KeyboardInterrupt:
        pass
    return 0
