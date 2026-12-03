"""Read-only GTK panel for live agents, their activity journal, and hardware load."""

import argparse
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta
from itertools import cycle
import math
import sys
import threading
import time

from . import journal, videos
from . import configuration as config
from .client import Client, DaemonError, DaemonUnavailable

ROW_LIMIT = 2000
STATES = {
    "waiting": "ASPETTA TE",
    "working": "AL LAVORO",
    "idle": "FERMO",
    "unknown": "—",
}
STATE_ORDER = {state: index for index, state in enumerate(STATES)}
KINDS = {"claude": "Claude", "codex": "Codex", "other": "Agente"}
CHIPS = {"all": "Tutto", "desktop": "Desktop", "shell": "Comandi", "file": "File", "errors": "Errori"}


def _number(value):
    return value if isinstance(value, (int, float)) and math.isfinite(value) else None


def _seconds(now, then):
    then = _number(then)
    return None if then is None else max(0, int(now - then))


def elapsed(seconds):
    if seconds is None:
        return ""
    minutes, sec = divmod(seconds, 60)
    hours, minute = divmod(minutes, 60)
    return f"{hours}:{minute:02}:{sec:02}" if hours else f"{minute}:{sec:02}"


def age(seconds):
    if seconds is None:
        return ""
    for size, unit in ((86400, "g"), (3600, "h"), (60, "min"), (1, "s")):
        if seconds >= size or size == 1:
            return f"da {seconds // size} {unit}"


def agent_state(agent):
    if agent.get("alive") is False:
        return "ended", "TERMINATO"
    state = agent.get("state") or "unknown"
    return state, STATES.get(state, STATES["unknown"])


def ordered_agents(agents):
    def order(agent):
        seen = _number(agent.get("seen"))
        return (agent.get("alive") is False, STATE_ORDER.get(agent.get("state"), STATE_ORDER["unknown"]), -(seen or 0))

    return sorted(agents, key=order)


def kind_name(kind):
    """The agent's own name: a kind the panel has no label for is shown as it is, never as a generic word."""
    kind = str(kind or "")
    if kind in KINDS and kind != "other":
        return KINDS[kind]
    name = kind if kind and kind != "other" else "Agente"
    return name[:1].upper() + name[1:]


def agent_title(agent):
    name = kind_name(agent.get("kind"))
    return f"{name} · {agent['pid']}" if agent.get("pid") is not None else name


NOTIFY_TURN_S = 60  # a turn shorter than this ends without a notification


def transitions(previous, agents, now):
    """What changed since the last look that the user should be told about, as (what, agent) pairs:
    `waiting` (the agent has just stopped to ask for the user), `resumed` (it no longer waits) and
    `finished` (a turn that lasted a while has ended). `previous` maps key -> (state, since) and is brought
    up to date; an agent seen for the first time tells nothing."""
    events, seen = [], set()
    for agent in agents:
        key = agent.get("key")
        state = agent_state(agent)[0]
        seen.add(key)
        before = previous.get(key)
        since = _number(agent.get("state_t"))
        previous[key] = state, since if since is not None else now
        if before is None or before[0] == state:
            continue
        if state == "waiting":
            events.append(("waiting", agent))
        elif before[0] == "waiting":
            events.append(("resumed", agent))
        if (
            state == "idle"
            and before[0] == "working"
            and now is not None
            and before[1] is not None
            and now - before[1] >= NOTIFY_TURN_S
        ):
            events.append(("finished", agent))
    for key in set(previous) - seen:
        if previous.pop(key)[0] == "waiting":
            events.append(("resumed", {"key": key}))
    return events


def silence(agent, now):
    seen = _number(agent.get("seen"))
    if agent_state(agent)[0] == "working" and not agent.get("current") and seen is not None and now - seen > 300:
        return f"nessun segnale {age(_seconds(now, seen))}"
    return ""


def _stamp(timestamp):
    try:
        return datetime.fromtimestamp(timestamp)
    except (OSError, OverflowError, TypeError, ValueError):
        return None


@dataclass(frozen=True)
class Activity:
    clock: str
    day: str
    who: str
    description: str
    kind: str
    category: str
    focus: str
    error: str
    searchable: str
    text: str
    cwd: str
    duration: str


def activity_row(entry):
    stamp = _stamp(entry.get("t"))
    who = journal.who(entry)
    kind = entry.get("agent") or who.partition(":")[0]
    if kind not in KINDS and kind != "manual":
        kind = "other"
    try:
        description = journal.describe(entry)
    except (TypeError, ValueError, KeyError, IndexError):
        description = str(entry.get("op") or "")
    focus = entry.get("focus")
    focus = " — ".join(str(focus[k]) for k in ("app", "title") if focus.get(k)) if isinstance(focus, dict) else ""
    error = str(entry.get("err") or "")
    details = entry.get("d")
    details = details if isinstance(details, dict) else {}
    full_text = next(
        (
            str(details[k])
            for k in ("cmd", "text", "message", "arg", "pattern", "query", "url", "desc")
            if details.get(k) is not None
        ),
        description,
    )
    ms = _number(entry.get("ms"))
    return Activity(
        stamp.strftime("%H:%M:%S") if stamp else "—",
        stamp.strftime("%Y-%m-%d") if stamp else "",
        who,
        description,
        kind,
        journal.category(entry),
        focus,
        error,
        " ".join((who, description, focus, error)).casefold(),
        full_text,
        str(entry.get("cwd") or ""),
        f"{ms:g} ms" if ms is not None else "",
    )


def matches(row, chip="all", show_reads=False, agent=None, search=""):
    return (
        (not agent or row.who == agent)
        and (show_reads or row.category != "look")
        and (chip == "all" or (bool(row.error) if chip == "errors" else row.category == chip))
        and search.casefold() in row.searchable
    )


class ActivityBuffer:
    """Track retained rows and return (removed from the front, appended) for the view."""

    def __init__(self, limit=ROW_LIMIT):
        self.limit = max(1, limit)
        self.rows = deque()
        self.pending = deque(maxlen=self.limit)
        self.pending_count = 0
        self.paused = False

    def _trim(self, incoming):
        removed = max(0, len(self.rows) + incoming - self.limit)
        for _ in range(removed):
            self.rows.popleft()
        return removed

    def push(self, rows):
        rows = list(rows)
        if self.paused:
            self.pending.extend(rows)
            self.pending_count += len(rows)
            return self._trim(len(self.pending)), []
        rows = rows[-self.limit :]
        removed = self._trim(len(rows))
        self.rows.extend(rows)
        return removed, rows

    def set_paused(self, paused):
        self.paused = paused
        if paused:
            return 0, []
        rows = list(self.pending)
        self.pending.clear()
        self.pending_count = 0
        return self.push(rows)


@dataclass(frozen=True)
class Meter:
    label: str
    text: str
    fraction: float
    warning: bool


def hardware_meters(snapshot):
    meters = []

    def add(label, value, unit, text=None):
        value = _number(value)
        if value is not None:
            meters.append(
                Meter(
                    label,
                    text or f"{value:.0f}{unit}",
                    min(1, max(0, value / 100)),
                    value > (80 if unit == " °C" else 85),
                )
            )

    def memory(label, source, prefix=""):
        used = _number(source.get(prefix + "used_mb"))
        total = _number(source.get(prefix + "total_mb"))
        pct = _number(source.get(prefix + "pct"))
        if used is not None and total is not None and total > 0:
            text = f"{used / 1024:.1f}/{total / 1024:.1f} GB"
            add(label, pct if pct is not None else 100 * used / total, "%", text)
        else:
            add(label, pct, "%")

    cpu = snapshot.get("cpu") or {}
    add("CPU", cpu.get("pct"), "%")
    add("Temp. CPU", cpu.get("temp_c"), " °C")
    memory("RAM", snapshot.get("mem") or {})
    gpus = snapshot.get("gpus") or []
    for i, gpu in enumerate(gpus):
        suffix = f" {gpu.get('index', i)}" if len(gpus) > 1 else ""
        add("GPU" + suffix, gpu.get("util_pct"), "%")
        memory("VRAM" + suffix, gpu, "vram_")
        add("Temp. GPU" + suffix, gpu.get("temp_c"), " °C")
    return meters


def _without_overlap(history, incoming):
    # The tail is opened before loading history. Drop the prefix already included by collect().
    if history:
        for i in range(len(incoming) - 1, -1, -1):
            if incoming[i] == history[-1]:
                size = min(i + 1, len(history))
                if incoming[i + 1 - size : i + 1] == history[-size:]:
                    return incoming[i + 1 :]
    return incoming


def _load_journal(tail, today):
    midnight = datetime.combine(today, datetime.min.time()).timestamp()
    tomorrow = datetime.combine(today + timedelta(days=1), datetime.min.time()).timestamp()

    def is_today(entry):
        return midnight <= entry["t"] < tomorrow

    today_entries = journal.collect(keep=is_today, since=midnight)
    history = journal.collect(limit=400)
    batch = tail.poll()
    new_today = _without_overlap(today_entries, list(filter(is_today, batch)))
    return history + _without_overlap(history, batch), len(today_entries) + len(new_today)


def _journal_worker(stop, emit):
    tail = None
    day, count = None, 0
    try:
        while not stop.is_set():
            try:
                today = datetime.now().date()
                if tail is None:
                    tail = journal.Tailer()
                    incoming, count = _load_journal(tail, today)
                else:
                    incoming = tail.poll()
                    if day != today:
                        count = 0
                    for entry in incoming:
                        stamp = _stamp(entry.get("t"))
                        count += stamp is not None and stamp.date() == today
                day = today
                emit([activity_row(entry) for entry in incoming], count)
            except OSError:
                if day is None and tail is not None:
                    tail.close()
                    tail = None
                emit([], None)
            stop.wait(0.4)
    finally:
        if tail is not None:
            tail.close()


def _daemon_worker(stop, emit):
    client = Client("panel", autostart=True, timeout=3.0)
    snapshot, turn = {}, 0
    try:
        while not stop.is_set():
            start = time.monotonic()
            agents, now = [], None
            status = "demone connesso"
            try:
                try:
                    reply = client.call("agents") or {}
                    agents = reply.get("agents") or []
                    now = _number(reply.get("now"))
                except DaemonError as error:
                    status = (
                        "dati degli agenti non disponibili"
                        if "unknown method" in str(error).casefold()
                        else "errore nel caricamento degli agenti"
                    )
                try:
                    if turn % 2 == 0:  # the sampler itself measures every two seconds
                        snapshot = (client.call("perf", kind="snapshot", text=False) or {}).get("snapshot") or {}
                except DaemonError:
                    snapshot = {}
                    status += " · dati hardware non disponibili"
            except DaemonUnavailable:
                snapshot = {}
                status = "demone non raggiungibile"
            turn += 1
            emit(agents, now, snapshot, status)
            stop.wait(max(0, 1 - (time.monotonic() - start)))
    finally:
        client.close()


def video_matches(video, agent=None, search=""):
    return (
        not agent or video.get("who") == agent
    ) and search.casefold() in f"{video.get('who') or ''} {video.get('name') or ''}".casefold()


def video_when(video, today=None):
    """`14:52` for a recording of today, `28 nov 21:32` for an older one."""
    stamp = _stamp(video.get("t"))
    if stamp is None:
        return "—"
    today = today or datetime.now().date()
    months = ("gen", "feb", "mar", "apr", "mag", "giu", "lug", "ago", "set", "ott", "nov", "dic")
    hour = stamp.strftime("%H:%M")
    return hour if stamp.date() == today else f"{stamp.day} {months[stamp.month - 1]} {hour}"


def video_key(video):
    """What makes a row of the recordings list look different."""
    return video["path"], video.get("bytes"), video.get("seconds"), video.get("active"), video.get("who")


def _videos_worker(stop, emit, wake):
    """The recordings on disk and what the journal knows about them, refreshed every few seconds (at once
    when `wake` is set)."""
    client = Client("panel-videos", autostart=False, timeout=3.0)
    cfg, known, tail = config.load(), None, None
    try:
        while not stop.is_set():
            try:
                if known is None:
                    tail = journal.Tailer()
                    known = videos.notes(journal.collect(keep=videos.is_record))
                else:
                    videos.notes(tail.poll(), known)
                directory, active = videos.default_directory(cfg), []
                try:
                    status = client.call("record", action="status") or {}
                    directory = status.get("directory") or directory
                    active = [r.get("path") for r in status.get("active") or []]
                except (DaemonError, DaemonUnavailable):
                    pass
                emit(videos.library(directory, known, active), directory)
            except OSError:
                emit([], "")
            wake.wait(3)
            wake.clear()
    finally:
        client.close()
        if tail is not None:
            tail.close()


def _demo_worker(stop, emit_daemon, emit_journal):
    now = time.time()
    root = "~/progetti/atlante"
    agents = [
        {
            "key": "claude:16511",
            "kind": "claude",
            "pid": 16511,
            "state": "working",
            "state_t": now - 180,
            "seen": now,
            "cwd": root,
            "model": "Claude Sonnet",
            "desktop": True,
            "current": {"text": "$ npm test -- --watch", "t": now - 42},
            "prompt": "Correggi i test che falliscono dopo la migrazione del catalogo.",
            "counts": {"shell": 12, "file": 4, "desktop": 30, "errors": 1},
        },
        {
            "key": "codex:10746",
            "kind": "codex",
            "pid": 10746,
            "state": "waiting",
            "state_t": now - 70,
            "seen": now - 70,
            "cwd": root,
            "model": "gpt-6.2-sol",
            "parent": "claude:16511",
            "waiting": "Serve il tuo permesso per accedere alla cartella dei risultati.",
            "prompt": "Controlla il report di integrazione per il nuovo catalogo.",
            "last": {"text": "$ python -m unittest", "err": True},
            "counts": {"shell": 4, "errors": 1},
        },
    ]
    snapshot = {
        "cpu": {"pct": 26, "temp_c": 53},
        "mem": {"used_mb": 4710, "total_mb": 30972},
        "gpus": [{"index": 0, "util_pct": 92, "temp_c": 74, "vram_used_mb": 2560, "vram_total_mb": 12282}],
    }
    samples = [
        (0, "prompt", {"text": agents[0]["prompt"]}, {}),
        (
            1,
            "shell",
            {"cmd": "python -m unittest\npython -m pytest tests/integration -q", "exit": 1},
            {"ms": 1850, "err": "exit 1 · test_catalog_import fallito"},
        ),
        (0, "edit", {"path": root + "/src/catalog.js", "add": 12, "del": 3}, {"ms": 21}),
        (0, "click", {"x": 150, "y": 320}, {"focus": {"app": "Firefox", "title": "Catalogo di prova"}}),
        (1, "read", {"path": root + "/README.md"}, {}),
        (2, "edit", {"path": "~/progetti/strumenti/README.md", "add": 3}, {}),
        (0, "shell", {"cmd": "npm test -- --watch"}, {"ms": 4200}),
        (1, "waiting", {"message": agents[1]["waiting"]}, {}),
        (0, "screenshot", {"size": [1430, 804]}, {"focus": {"app": "Firefox", "title": "Catalogo di prova"}}),
    ]

    def entry(sample, stamp):
        index, op, details, extra = sample
        agent = agents[index]
        return {
            "t": stamp,
            "agent": agent["kind"],
            "key": agent["key"],
            "cwd": agent["cwd"],
            "op": op,
            "d": details,
            **extra,
        }

    date = datetime.fromtimestamp(now).date() - timedelta(days=1)
    yesterday = datetime.combine(date, datetime.min.time()).timestamp()
    history = [entry(sample, yesterday + 50000 + i * 9) for i, sample in enumerate(samples)]
    count = 72
    stream = cycle(samples)
    history += [entry(next(stream), now - (count - i) * 120) for i in range(count)]
    day = datetime.fromtimestamp(now).date()
    count = sum(datetime.fromtimestamp(e["t"]).date() == day for e in history)
    emit_journal([activity_row(e) for e in history], count)
    while not stop.is_set():
        emit_daemon(agents, time.time(), snapshot, "modalità dimostrativa")
        if stop.wait(2):
            break
        stamp = time.time()
        new_day = datetime.fromtimestamp(stamp).date()
        count = count + 1 if new_day == day else 1
        day = new_day
        emit_journal([activity_row(entry(next(stream), stamp))], count)


CSS = """
.panel-window { background-color: @window_bg_color; background-image: none; }
.panel-strip { padding: 12px 16px; }
.panel-metric { padding: 2px 9px; }
.panel-meter { margin-top: 3px; }
levelbar.panel-meter trough {
    background: alpha(@window_fg_color, .13);
    padding: 0;
    border: 0;
    border-radius: 4px;
    box-shadow: none;
}
levelbar.panel-meter trough block {
    min-width: 0;
    min-height: 4px;
    border: 0;
    border-radius: 4px;
    box-shadow: none;
}
levelbar.panel-meter trough block.empty { background: transparent; }
levelbar.panel-meter trough block.filled { background-color: @accent_color; }
levelbar.panel-meter.warm trough block.filled { background-color: @warning_color; }
.panel-heading { font-weight: 700; }
.panel-chip { min-height: 26px; padding: 2px 10px; border-radius: 20px; }
.panel-chip:checked { background-color: alpha(@accent_color, .17); color: @accent_color; }
.panel-card {
    border: 1px solid alpha(@window_fg_color, .15);
    border-radius: 12px;
    padding: 11px;
    background-color: @card_bg_color;
    color: @card_fg_color;
}
.panel-card:hover { background-color: mix(@card_bg_color, @card_fg_color, .05); }
.panel-card.waiting {
    border-color: alpha(@warning_color, .64);
    background-color: mix(@card_bg_color, @warning_color, .11);
}
.panel-card:checked { box-shadow: inset 0 0 0 2px @accent_color; }
.panel-card.ended { opacity: .63; }
.panel-card-title { font-weight: 700; }
.panel-badge {
    border-radius: 5px;
    padding: 2px 6px;
    font-weight: 700;
    background-color: alpha(@card_fg_color, .08);
}
.panel-badge.working { background-color: alpha(@accent_color, .14); color: @accent_color; }
.panel-badge.waiting { background-color: alpha(@warning_color, .18); color: @warning_color; }
.panel-dot { min-width: 8px; min-height: 8px; border-radius: 100%; }
.panel-dot.claude { background-color: #D97757; }
.panel-dot.codex { background-color: #8E8E93; }
.panel-dot.other { background-color: #4A90D9; }
.panel-who { font-weight: 600; }
.panel-who.claude { color: mix(#D97757, @window_fg_color, .30); }
.panel-who.codex { color: mix(#8E8E93, @window_fg_color, .36); }
.panel-who.other { color: mix(#4A90D9, @window_fg_color, .30); }
.panel-who.manual { color: mix(#78a76c, @window_fg_color, .36); }
.panel-day {
    padding: 5px 9px;
    background-color: mix(@window_bg_color, @window_fg_color, .055);
    font-weight: 600;
}
.panel-event { padding: 4px 9px; }
.panel-compact { font-size: .89em; }
.panel-warning { color: @warning_color; }
.panel-error { color: @error_color; }
.panel-error.dim-label { opacity: .85; }
.panel-screen { background-color: #101010; }
.panel-recording { color: @error_color; font-weight: 700; }
"""


def _application(Adw, Gdk, Gio, GLib, GObject, Gst, Gtk, Pango, demo):
    def box(vertical=False, spacing=0):
        return Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL if vertical else Gtk.Orientation.HORIZONTAL, spacing=spacing
        )

    def margins(widget, horizontal, vertical):
        widget.set_margin_start(horizontal)
        widget.set_margin_end(horizontal)
        widget.set_margin_top(vertical)
        widget.set_margin_bottom(vertical)

    def label(text="", *classes, lines=1, expand=False):
        widget = Gtk.Label(label=text, xalign=0, hexpand=expand, ellipsize=Pango.EllipsizeMode.END)
        if lines > 1:
            widget.set_wrap(True)
            widget.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
            widget.set_max_width_chars(32)
            widget.set_lines(lines)
        else:
            widget.set_single_line_mode(True)
        for name in classes:
            widget.add_css_class(name)
        return widget

    def scroller(child):
        return Gtk.ScrolledWindow(child=child, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)

    def fill(widget, text):
        widget.set_text(text.replace("\x00", "�"))
        widget.set_visible(bool(text))

    class Item(GObject.Object):
        def __init__(self, row):
            super().__init__()
            self.row = row

    class AgentCard(Gtk.ToggleButton):
        def __init__(self, kind):
            super().__init__()
            self.add_css_class("panel-card")
            column = box(True, 5)
            self.set_child(column)
            title_line = box(spacing=7)
            column.append(title_line)
            dot = Gtk.Box(valign=Gtk.Align.CENTER)
            dot.add_css_class("panel-dot")
            dot.add_css_class(kind)
            title_line.append(dot)
            self.title = label("", "panel-card-title", expand=True)
            title_line.append(self.title)
            self.screen = Gtk.Image.new_from_icon_name("video-display-symbolic")
            self.screen.set_tooltip_text("Sta usando lo schermo")
            title_line.append(self.screen)
            self.badge = label("", "panel-badge", "panel-compact")
            title_line.append(self.badge)

            self.identity = label("", "dim-label", "panel-compact")
            column.append(self.identity)
            self.parent = label("", "dim-label", "panel-compact")
            column.append(self.parent)
            self.waiting = label("", "panel-warning", lines=2)
            column.append(self.waiting)

            task_line = box(spacing=7)
            column.append(task_line)
            self.task_line = task_line
            self.task = label("", expand=True)
            self.timer = label("", "numeric", "panel-compact")
            task_line.append(self.task)
            task_line.append(self.timer)
            self.prompt = label("", lines=2)
            column.append(self.prompt)
            self.silence = label("", "panel-warning", "panel-compact")
            column.append(self.silence)
            self.meta = label("", "dim-label", "panel-compact", lines=2)
            column.append(self.meta)
            self.state = None

        def update(self, agent, now):
            state, title = agent_state(agent)
            if self.state != state:
                if self.state:
                    self.remove_css_class(self.state)
                    self.badge.remove_css_class(self.state)
                self.add_css_class(state)
                self.badge.add_css_class(state)
                self.state = state
            fill(self.title, agent_title(agent))
            fill(self.badge, title)
            self.screen.set_visible(bool(agent.get("desktop")))
            cwd = journal.short_path(agent.get("cwd"))
            fill(self.identity, " · ".join(value for value in (cwd, agent.get("model")) if value))
            parent = agent.get("parent")
            fill(self.parent, f"avviato da {parent}" if parent else "")
            waiting = agent.get("waiting")
            fill(self.waiting, " ".join(str(waiting).split()) if state == "waiting" and waiting else "")

            current = agent.get("current") if state != "ended" else None
            task = current or agent.get("last") or {}
            text = task.get("text") or task.get("op") or ""
            prefix = "▶ " if current else "✗ " if task.get("err") else ""
            fill(self.task, prefix + str(text) if text else "")
            self.task_line.set_visible(bool(text))
            self.task.set_css_classes(["dim-label"] if not current else [])
            if task.get("err") and not current:
                self.task.add_css_class("panel-error")
            fill(self.timer, elapsed(_seconds(now, current.get("t"))) if current and now is not None else "")
            prompt = agent.get("prompt")
            fill(self.prompt, "«" + " ".join(str(prompt).split()) + "»" if prompt else "")
            fill(self.silence, silence(agent, now) if now is not None else "")

            counts = agent.get("counts") or {}
            parts = [age(_seconds(now, agent.get("state_t"))) if now is not None else ""]
            names = {
                "shell": ("comando", "comandi"),
                "file": ("file", "file"),
                "desktop": ("desktop", "desktop"),
                "errors": ("errore", "errori"),
            }
            for key, (singular, plural) in names.items():
                count = counts.get(key)
                if count:
                    parts.append(f"{count} {singular if count == 1 else plural}")
            fill(self.meta, " · ".join(filter(None, parts)))

    class Player:
        """Plays a recording into a Gtk.Picture (GStreamer playbin + the GTK 4 paintable sink)."""

        def __init__(self, picture, changed):
            self.changed = changed
            self.path, self.playing, self.ended, self.error = None, False, False, ""
            self.bin = Gst.ElementFactory.make("playbin", None)
            sink = Gst.ElementFactory.make("gtk4paintablesink", None)
            self.ok = self.bin is not None and sink is not None
            if not self.ok:
                return
            self.bin.set_property("video-sink", sink)
            picture.set_paintable(sink.get_property("paintable"))
            self.bus = self.bin.get_bus()
            self.bus.add_signal_watch()
            self.bus.connect("message", self._message)

        def load(self, path):
            if not self.ok:
                return
            self.bin.set_state(Gst.State.NULL)
            self.path, self.error, self.ended, self.playing = path, "", False, bool(path)
            if path:
                self.bin.set_property("uri", Gst.filename_to_uri(path))
                self.bin.set_state(Gst.State.PLAYING)
            self.changed()

        def toggle(self):
            if not self.ok or not self.path or self.error:
                return
            if self.ended:
                self.seek(0)
            self.playing = not self.playing
            self.bin.set_state(Gst.State.PLAYING if self.playing else Gst.State.PAUSED)
            self.changed()

        def seek(self, seconds):
            if self.ok and self.path:
                self.ended = False
                self.bin.seek_simple(
                    Gst.Format.TIME, Gst.SeekFlags.FLUSH | Gst.SeekFlags.ACCURATE, max(0, int(seconds * Gst.SECOND))
                )

        def times(self):
            """(position, duration) in seconds; None for what is not known yet."""
            if not self.ok or not self.path:
                return None, None
            got_p, position = self.bin.query_position(Gst.Format.TIME)
            got_d, duration = self.bin.query_duration(Gst.Format.TIME)
            return (position / Gst.SECOND if got_p else None, duration / Gst.SECOND if got_d and duration > 0 else None)

        def _message(self, _bus, message):
            if message.type == Gst.MessageType.EOS:
                self.playing, self.ended = False, True
                self.bin.set_state(Gst.State.PAUSED)
                self.changed()
            elif message.type == Gst.MessageType.ERROR:
                self.error, self.playing = message.parse_error()[0].message, False
                self.bin.set_state(Gst.State.NULL)
                self.changed()

        def close(self):
            if self.ok:
                self.bin.set_state(Gst.State.NULL)
                self.bus.remove_signal_watch()

    class Panel(Adw.ApplicationWindow):
        def __init__(self, app):
            super().__init__(application=app, title="Agenti", default_width=1180, default_height=760)
            self.add_css_class("panel-window")
            self.set_size_request(760, 480)
            self.stop = threading.Event()
            self.buffer = ActivityBuffer()
            self.agent = None
            self.chip = "all"
            self.query = ""
            self.show_reads = False
            self.follow = True
            self.after_paint = None
            self.agents = []
            self.cards = {}
            self.card_order = []
            self.agent_time = None
            self.journal_count = 0
            self.status = "connessione al demone…"
            self.known_states = None  # key -> (state, since): None until the first reply
            self.notify = True
            self.videos, self.video_dir, self.video_keys = [], "", None
            self.notice, self.notice_until = "", 0.0  # a message that stays in the status line a while
            self.wake_videos = threading.Event()

            layout = Adw.ToolbarView()
            self.set_content(layout)
            layout.add_top_bar(self._header())
            main = box(True)
            layout.set_content(main)
            main.append(self.search_bar)
            self.hardware = Gtk.FlowBox(
                homogeneous=True, max_children_per_line=6, selection_mode=Gtk.SelectionMode.NONE
            )
            self.hardware.add_css_class("panel-strip")
            self.hardware_widgets = {}
            self.hardware.set_visible(False)
            main.append(self.hardware)
            main.append(Gtk.Separator())

            body = Gtk.Paned(
                orientation=Gtk.Orientation.HORIZONTAL,
                position=332,
                vexpand=True,
                resize_start_child=False,
                shrink_start_child=False,
                shrink_end_child=False,
            )
            main.append(body)
            body.set_start_child(self._agents_pane())
            self.pages = Adw.ViewStack()
            self.pages.add_titled_with_icon(self._activity_pane(), "activity", "Attività", "view-list-symbolic")
            self.pages.add_titled_with_icon(self._videos_pane(), "videos", "Registrazioni", "camera-video-symbolic")
            self.pages.connect("notify::visible-child-name", self._page_changed)
            body.set_end_child(self.pages)
            self.header.set_title_widget(Adw.ViewSwitcher(stack=self.pages, policy=Adw.ViewSwitcherPolicy.WIDE))
            self.status_line = label("", "dim-label", "panel-compact")
            self.status_line.set_tooltip_text(journal.FILE)
            margins(self.status_line, 16, 7)
            main.append(Gtk.Separator())
            main.append(self.status_line)
            self._update_status()
            self.connect("map", lambda *_: self._schedule_scroll())
            self.connect("close-request", self._close)
            self.tick = GLib.timeout_add_seconds(1, self._update_timers)
            self.video_tick = GLib.timeout_add(250, self._update_player)
            threading.Thread(
                target=_videos_worker,
                name="_videos_worker",
                daemon=True,
                args=(self.stop, self._deliver(self._receive_videos), self.wake_videos),
            ).start()
            if demo:
                self._start(_demo_worker, self._receive_daemon, self._receive_journal)
            else:
                self._start(_journal_worker, self._receive_journal)
                self._start(_daemon_worker, self._receive_daemon)

        def _action(self, name, callback):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", lambda *_: callback())
            self.add_action(action)

        def _header(self):
            header = self.header = Adw.HeaderBar()
            search = Gtk.ToggleButton(icon_name="system-search-symbolic", tooltip_text="Cerca nell’attività")
            self.pause = Gtk.ToggleButton(icon_name="media-playback-pause-symbolic", tooltip_text="Metti in pausa")
            self.pause.connect("toggled", self._toggle_pause)
            menu = Gio.Menu()
            self._action("latest", self._latest)
            self._action("reset", self._reset)
            self._action("close", self.close)
            notify = Gio.SimpleAction.new_stateful("notify", None, GLib.Variant.new_boolean(True))
            notify.connect("change-state", self._notify_changed)
            self.add_action(notify)
            menu.append("Avvisami quando un agente aspetta o ha finito", "win.notify")
            menu.append("Vai all’ultima attività", "win.latest")
            menu.append("Azzera filtri", "win.reset")
            menu.append("Chiudi", "win.close")
            header.pack_end(Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu, tooltip_text="Menu"))
            header.pack_end(self.pause)
            header.pack_end(search)

            self.search_entry = Gtk.SearchEntry(placeholder_text="Cerca agente, operazione, finestra o errore")
            self.search_entry.set_size_request(360, -1)
            self.search_entry.set_hexpand(True)
            self.search_entry.connect("search-changed", self._search_changed)
            self.search_bar = Gtk.SearchBar(child=self.search_entry)
            self.search_bar.connect_entry(self.search_entry)
            self.search_bar.bind_property("search-mode-enabled", search, "active", GObject.BindingFlags.BIDIRECTIONAL)
            self.search_bar.connect("notify::search-mode-enabled", self._search_mode_changed)
            self._action("search", lambda: search.set_active(not search.get_active()))
            self.get_application().set_accels_for_action("win.search", ["<Primary>f"])
            self.get_application().set_accels_for_action("win.close", ["<Primary>w"])
            return header

        def _agents_pane(self):
            pane = box(True, 8)
            pane.set_size_request(286, -1)
            heading = label("Agenti", "panel-heading", expand=True)
            margins(heading, 16, 9)
            pane.append(heading)

            self.agent_cards = box(True, 8)
            margins(self.agent_cards, 12, 2)
            self.empty_agents = label("Nessun agente in esecuzione", "dim-label")
            margins(self.empty_agents, 4, 5)
            self.agent_cards.append(self.empty_agents)
            pane.append(scroller(self.agent_cards))
            return pane

        def _activity_pane(self):
            pane = box(True, 0)
            pane.set_hexpand(True)
            toolbar = box(True, 6)
            margins(toolbar, 12, 7)
            pane.append(toolbar)
            heading = box(spacing=8)
            toolbar.append(heading)
            heading.append(label("Attività", "panel-heading", expand=True))
            self.pending_hint = label("", "dim-label", "panel-compact")
            self.pending_hint.set_visible(False)
            heading.append(self.pending_hint)
            self.reads = Gtk.CheckButton(label="Mostra letture")
            self.reads.connect("toggled", self._reads_changed)
            heading.append(self.reads)
            chips = box(spacing=5)
            toolbar.append(chips)
            self.all_chip = None
            for key, title in CHIPS.items():
                button = Gtk.ToggleButton(label=title)
                button.add_css_class("panel-chip")
                if self.all_chip is None:
                    self.all_chip = button
                    button.set_active(True)
                else:
                    button.set_group(self.all_chip)
                button.connect("toggled", self._chip_changed, key)
                chips.append(button)
            self.agent_hint = Gtk.Button(icon_name="edit-clear-symbolic", tooltip_text="Mostra tutti gli agenti")
            self.agent_hint.add_css_class("flat")
            self.agent_hint.set_visible(False)
            self.agent_hint.connect("clicked", lambda *_: self._select_agent(None))
            chips.append(self.agent_hint)

            self.store = Gio.ListStore.new(Item)
            self.predicate = Gtk.CustomFilter.new(
                lambda item: matches(item.row, self.chip, self.show_reads, self.agent, self.query)
            )
            filtered = Gtk.FilterListModel(model=self.store, filter=self.predicate)
            by_day = Gtk.CustomSorter.new(lambda a, b, *_: (a.row.day > b.row.day) - (a.row.day < b.row.day))
            self.model = Gtk.SortListModel(model=filtered, section_sorter=by_day)
            self.selection = Gtk.SingleSelection(model=self.model, autoselect=False, can_unselect=True)
            self.selection.connect("notify::selected-item", self._show_details)
            factory = Gtk.SignalListItemFactory()
            factory.connect("setup", self._setup_row)
            factory.connect("bind", self._bind_row)
            self.view = Gtk.ListView(model=self.selection, factory=factory)
            day_factory = Gtk.SignalListItemFactory()
            day_factory.connect("setup", lambda _, header: header.set_child(label("", "panel-day", "panel-compact")))
            day_factory.connect("bind", lambda _, header: fill(header.get_child(), header.get_item().row.day))
            self.view.set_header_factory(day_factory)
            scroll = scroller(self.view)
            wheel = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.VERTICAL)
            wheel.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
            wheel.connect("scroll", self._wheel)
            scroll.add_controller(wheel)
            self.adjustment = scroll.get_vadjustment()
            self.adjustment.connect("changed", self._scroll_changed)
            self.adjustment.connect("value-changed", self._scroll_moved)
            self.empty_activity = Gtk.Label(label="Nessuna attività da mostrare", vexpand=True)
            self.empty_activity.add_css_class("dim-label")
            self.activity_stack = Gtk.Stack(vexpand=True)
            self.activity_stack.add_named(scroll, "list")
            self.activity_stack.add_named(self.empty_activity, "empty")
            self.activity_stack.set_visible_child_name("empty")
            self.model.connect("items-changed", self._sync_activity)
            pane.append(Gtk.Separator())
            pane.append(self.activity_stack)

            self.details = box(True)
            self.details.set_visible(False)
            self.details.append(Gtk.Separator())
            detail_heading = box(spacing=6)
            margins(detail_heading, 12, 2)
            detail_heading.append(label("Dettagli dell’operazione", "panel-heading", "panel-compact", expand=True))
            close = Gtk.Button(icon_name="window-close-symbolic", tooltip_text="Chiudi dettagli")
            close.add_css_class("flat")
            close.connect("clicked", lambda *_: self.selection.set_selected(Gtk.INVALID_LIST_POSITION))
            detail_heading.append(close)
            self.details.append(detail_heading)
            self.detail_text = Gtk.TextView(
                editable=False,
                cursor_visible=True,
                monospace=True,
                wrap_mode=Gtk.WrapMode.WORD_CHAR,
                left_margin=12,
                right_margin=12,
                top_margin=3,
                bottom_margin=6,
            )
            detail_scroll = scroller(self.detail_text)
            detail_scroll.set_vexpand(False)
            detail_scroll.set_min_content_height(132)
            self.details.append(detail_scroll)
            pane.append(self.details)
            return pane

        def _videos_pane(self):
            pane = Gtk.Paned(
                orientation=Gtk.Orientation.VERTICAL,
                position=400,
                hexpand=True,
                shrink_start_child=False,
                shrink_end_child=False,
                resize_end_child=False,
            )
            viewer = box(True)
            viewer.set_size_request(-1, 170)
            self.picture = Gtk.Picture(content_fit=Gtk.ContentFit.CONTAIN, can_shrink=True, hexpand=True, vexpand=True)
            screen = box()
            screen.add_css_class("panel-screen")
            screen.append(self.picture)
            self.video_hint = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER, vexpand=True)
            self.video_hint.add_css_class("dim-label")
            margins(self.video_hint, 24, 12)
            self.video_stack = Gtk.Stack(vexpand=True)
            self.video_stack.add_named(self.video_hint, "hint")
            self.video_stack.add_named(screen, "video")
            viewer.append(self.video_stack)
            self.player = Player(self.picture, self._player_changed)

            controls = box(spacing=6)
            margins(controls, 12, 5)
            self.play = Gtk.Button(icon_name="media-playback-start-symbolic", tooltip_text="Riproduci")
            self.play.connect("clicked", lambda *_: self.player.toggle())
            self.seek = Gtk.Scale(orientation=Gtk.Orientation.HORIZONTAL, hexpand=True, draw_value=False)
            self.seek.set_range(0, 1)
            self.seek.connect("change-value", self._seek_requested)
            self.video_time = label("", "numeric", "panel-compact")
            self.video_time.set_width_chars(11)
            self.video_time.set_xalign(1)
            controls.append(self.play)
            controls.append(self.seek)
            controls.append(self.video_time)
            self.video_buttons = [self.play, self.seek]
            for icon, tip, action in (
                ("video-x-generic-symbolic", "Apri nel lettore video", self._open_video),
                ("folder-open-symbolic", "Mostra nella cartella", self._show_video),
                ("user-trash-symbolic", "Sposta nel cestino", self._trash_video),
            ):
                button = Gtk.Button(icon_name=icon, tooltip_text=tip)
                button.add_css_class("flat")
                button.connect("clicked", lambda *_, run=action: run())
                controls.append(button)
                self.video_buttons.append(button)
            viewer.append(controls)
            pane.set_start_child(viewer)

            self.video_store = Gio.ListStore.new(Item)
            self.video_filter = Gtk.CustomFilter.new(lambda item: video_matches(item.row, self.agent, self.query))
            self.video_selection = Gtk.SingleSelection(
                model=Gtk.FilterListModel(model=self.video_store, filter=self.video_filter),
                autoselect=False,
                can_unselect=True,
            )
            self.video_selection.connect("notify::selected-item", self._video_selected)
            factory = Gtk.SignalListItemFactory()
            factory.connect("setup", self._setup_video)
            factory.connect("bind", self._bind_video)
            self.video_list = Gtk.ListView(model=self.video_selection, factory=factory)
            self.video_empty = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER, vexpand=True)
            self.video_empty.add_css_class("dim-label")
            margins(self.video_empty, 24, 12)
            self.video_list_stack = Gtk.Stack()
            self.video_list_stack.set_size_request(-1, 150)
            self.video_list_stack.add_named(self.video_empty, "empty")
            self.video_list_stack.add_named(scroller(self.video_list), "list")
            self.video_selection.connect("items-changed", lambda *_: self._sync_videos())
            pane.set_end_child(self.video_list_stack)
            self._player_changed()
            self._sync_videos()
            return pane

        def _setup_video(self, _, item):
            line = box(spacing=10)
            line.add_css_class("panel-event")
            when = label("", "dim-label", "numeric", "panel-compact")
            when.set_width_chars(8)
            who = label("", "panel-who", "panel-compact")
            who.set_width_chars(14)
            who.set_max_width_chars(15)
            body = box(True, 1)
            body.set_hexpand(True)
            name = label()
            facts = label("", "dim-label", "panel-compact")
            body.append(name)
            body.append(facts)
            live = label("● in registrazione", "panel-recording", "panel-compact")
            for widget in (when, who, body, live):
                line.append(widget)
            line.fields = when, who, name, facts, live
            item.set_child(line)

        def _bind_video(self, _, item):
            video = item.get_item().row
            when, who, name, facts, live = item.get_child().fields
            kind = video["agent"] if video["agent"] in KINDS or video["agent"] == "manual" else "other"
            who.set_css_classes(["panel-who", "panel-compact", kind])
            fill(when, video_when(video))
            fill(who, video["who"] or "—")
            who.set_visible(True)
            fill(name, video["name"])
            fill(facts, " · ".join(filter(None, videos.facts(video))))
            live.set_visible(bool(video["active"]))

        def _sync_videos(self):
            empty = not self.video_selection.get_n_items()
            self.video_list_stack.set_visible_child_name("empty" if empty else "list")
            if not empty:
                return
            if self.videos:
                fill(self.video_empty, "Nessuna registrazione corrisponde ai filtri")
            else:
                where = journal.short_path(self.video_dir) if self.video_dir else ""
                fill(
                    self.video_empty,
                    "Nessuna registrazione"
                    + (f" in {where}" if where else "")
                    + "\nGli agenti le creano con lo strumento record; tu con: pcctl record start",
                )

        def _receive_videos(self, found, directory):
            self.videos, self.video_dir = found, directory
            keys = [video_key(v) for v in found]
            if keys != self.video_keys:
                self.video_keys = keys
                playing = self.player.path
                self.video_store.splice(0, self.video_store.get_n_items(), [Item(v) for v in found])
                if playing:  # the list was rebuilt: put the selection back where it was
                    model = self.video_selection
                    at = next((i for i in range(model.get_n_items()) if model.get_item(i).row["path"] == playing), None)
                    if at is not None:
                        model.set_selected(at)
                    elif not any(v["path"] == playing for v in found):
                        self.player.load(None)  # the file is gone
            self._sync_videos()

        def _video_selected(self, selection, _):
            item = selection.get_selected_item()
            path = item.row["path"] if item is not None else None
            if path and path != self.player.path:
                self.player.load(path)

        def _selected_video(self):
            return next((v for v in self.videos if v["path"] == self.player.path), None)

        def _player_changed(self):
            player, video = self.player, None
            video = self._selected_video() if player.path else None
            if not player.ok:
                fill(
                    self.video_hint,
                    "Il lettore integrato non è disponibile qui (manca gtk4paintablesink): "
                    "apri le registrazioni con il lettore video.",
                )
            elif player.error:
                fill(
                    self.video_hint, f"Non riesco a riprodurre {video['name'] if video else 'il file'}:\n{player.error}"
                )
            else:
                fill(self.video_hint, "Seleziona una registrazione per guardarla")
            self.video_stack.set_visible_child_name(
                "video" if player.path and player.ok and not player.error else "hint"
            )
            self.play.set_icon_name(
                "media-playback-pause-symbolic" if player.playing else "media-playback-start-symbolic"
            )
            self.play.set_tooltip_text("Pausa" if player.playing else "Riproduci")
            for widget in self.video_buttons:
                widget.set_sensitive(bool(player.path))
            self._update_player()

        def _update_player(self):
            position, duration = self.player.times()
            if duration:
                self.seek.set_range(0, duration)
                if position is not None:
                    self.seek.set_value(min(position, duration))
            elif not self.player.path:
                self.seek.set_range(0, 1)
                self.seek.set_value(0)
            fill(self.video_time, f"{videos.clock(position or 0)} / {videos.clock(duration)}" if duration else "")
            return GLib.SOURCE_CONTINUE

        def _seek_requested(self, _scale, _scroll, value):
            self.player.seek(value)
            return False

        def _page_changed(self, *_):
            if self.pages.get_visible_child_name() != "videos" and self.player.playing:
                self.player.toggle()  # do not keep playing a video nobody is looking at

        def _open_video(self):
            if self.player.path:
                if self.player.playing:
                    self.player.toggle()
                try:
                    Gio.AppInfo.launch_default_for_uri(Gio.File.new_for_path(self.player.path).get_uri(), None)
                except GLib.Error as error:
                    self._say(f"Nessun lettore video per questo file: {error.message}")

        def _show_video(self):
            if not self.player.path:
                return
            uri = Gio.File.new_for_path(self.player.path).get_uri()
            try:
                Gio.bus_get_sync(Gio.BusType.SESSION, None).call_sync(
                    "org.freedesktop.FileManager1",
                    "/org/freedesktop/FileManager1",
                    "org.freedesktop.FileManager1",
                    "ShowItems",
                    GLib.Variant("(ass)", ([uri], "")),
                    None,
                    Gio.DBusCallFlags.NONE,
                    3000,
                    None,
                )
            except GLib.Error:
                Gio.AppInfo.launch_default_for_uri(Gio.File.new_for_path(self.player.path).get_parent().get_uri(), None)

        def _trash_video(self):
            video = self._selected_video()
            if video is None:
                return
            if video["active"]:
                self._say("La registrazione è ancora in corso: fermala prima (pcctl record stop)")
                return
            # Wide layout: with the default width the two buttons fit side by side only just, and the dialog
            # flips between its two arrangements under the pointer.
            dialog = Adw.AlertDialog(
                heading="Spostare la registrazione nel cestino?", body=video["name"], prefer_wide_layout=True
            )
            dialog.add_response("cancel", "Annulla")
            dialog.add_response("trash", "Sposta nel cestino")
            dialog.set_response_appearance("trash", Adw.ResponseAppearance.DESTRUCTIVE)
            dialog.set_default_response("cancel")
            dialog.set_close_response("cancel")

            def answered(_dialog, response):
                if response != "trash":
                    return
                try:
                    Gio.File.new_for_path(video["path"]).trash(None)
                except GLib.Error as error:
                    self._say(f"Non riesco a spostare {video['name']} nel cestino: {error.message}")
                    return
                self.player.load(None)
                self.video_selection.set_selected(Gtk.INVALID_LIST_POSITION)
                self.wake_videos.set()

            dialog.connect("response", answered)
            dialog.present(self)

        def _setup_row(self, _, item):
            line = box(spacing=10)
            line.add_css_class("panel-event")
            clock = label("", "dim-label", "numeric", "panel-compact")
            clock.set_width_chars(8)
            clock.set_valign(Gtk.Align.START)
            who = label("", "panel-who", "panel-compact")
            who.set_width_chars(14)
            who.set_max_width_chars(15)
            who.set_valign(Gtk.Align.START)
            line.append(clock)
            line.append(who)
            body = box(True, 1)
            body.set_hexpand(True)
            description = label()
            focus = label("", "dim-label", "panel-compact")
            error = label("", "panel-error", "panel-compact")
            for widget in (description, focus, error):
                body.append(widget)
            line.append(body)
            line.fields = clock, who, description, focus, error
            item.set_child(line)

        def _bind_row(self, _, item):
            row = item.get_item().row
            clock, who, description, focus, error = item.get_child().fields
            who.set_css_classes(["panel-who", "panel-compact", row.kind])
            fill(clock, row.clock)
            fill(who, row.who)
            fill(description, " ".join(row.description.splitlines()))
            fill(focus, f"· {row.focus}" if row.focus else "")
            fill(error, "✗ " + " ".join(row.error.splitlines()) if row.error else "")

        def _show_details(self, selection, _):
            item = selection.get_selected_item()
            self.details.set_visible(item is not None)
            if item is None:
                return
            # Reading an operation: stop following the stream, and keep the row in sight when the list
            # shrinks to make room for its details.
            self.follow = False
            self._cancel_scroll()
            position = selection.get_selected()
            GLib.idle_add(lambda: self.view.scroll_to(position, Gtk.ListScrollFlags.NONE, None) and False)
            row = item.row
            lines = [" · ".join(filter(None, (row.day, row.clock, row.who)))]
            lines.extend(("", row.text, ""))
            for title, value in (
                ("Cartella", row.cwd),
                ("Durata", row.duration),
                ("Finestra", row.focus),
                ("Errore", row.error),
            ):
                if value:
                    lines.append(f"{title}  {value}")
            self.detail_text.get_buffer().set_text("\n".join(lines).replace("\x00", "�"))

        def _sync_activity(self, *_):
            self.activity_stack.set_visible_child_name("list" if self.model.get_n_items() else "empty")
            self._schedule_scroll()

        def _schedule_scroll(self):
            clock = self.get_frame_clock()
            if self.follow and self.after_paint is None and clock is not None:
                self.after_paint = clock, clock.connect("after-paint", self._scroll_to_end)
                clock.request_phase(Gdk.FrameClockPhase.AFTER_PAINT)

        def _scroll_to_end(self, _):
            if self.follow:
                adj = self.adjustment
                adj.set_value(adj.get_upper() - adj.get_page_size())
            self._cancel_scroll()

        def _cancel_scroll(self):
            if self.after_paint is not None:
                clock, handler = self.after_paint
                clock.disconnect(handler)
                self.after_paint = None

        def _scroll_changed(self, _):
            self._schedule_scroll()

        def _wheel(self, _, _dx, dy):
            if dy < 0 and self.adjustment.get_upper() > self.adjustment.get_page_size():
                self.follow = False
            return False

        def _scroll_moved(self, adj):
            if self.after_paint is None or not self.follow:
                self.follow = adj.get_upper() - adj.get_page_size() - adj.get_value() <= 2

        def _latest(self):
            self.follow = True
            self._schedule_scroll()

        def _refilter(self):
            self.selection.set_selected(Gtk.INVALID_LIST_POSITION)
            self.follow = True
            self.predicate.changed(Gtk.FilterChange.DIFFERENT)
            self.video_filter.changed(Gtk.FilterChange.DIFFERENT)
            self._schedule_scroll()

        def _chip_changed(self, button, key):
            if button.get_active():
                self.chip = key
                self._refilter()

        def _reads_changed(self, button):
            self.show_reads = button.get_active()
            self._refilter()

        def _search_changed(self, entry):
            self.query = entry.get_text().strip().casefold()
            self._refilter()

        def _search_mode_changed(self, bar, _):
            if not bar.get_search_mode() and self.search_entry.get_text():
                self.search_entry.set_text("")
                self._search_changed(self.search_entry)

        def _select_agent(self, key):
            self.agent = key if key != self.agent else None
            for key, card in self.cards.items():
                card.set_active(key == self.agent)
            self.agent_hint.set_visible(self.agent is not None)
            self._refilter()

        def _reset(self):
            self.all_chip.set_active(True)
            self.reads.set_active(False)
            self.search_entry.set_text("")
            self.query = ""
            self._select_agent(None)

        def _apply_rows(self, removed, rows):
            if not removed and not rows:
                return
            # Keep following while GTK adjusts the viewport anchor during a head trim.
            self._schedule_scroll()
            if removed == self.store.get_n_items():
                self.store.splice(0, removed, [Item(row) for row in rows])
            else:
                if removed:
                    self.store.splice(0, removed, [])
                if rows:
                    self.store.splice(self.store.get_n_items(), 0, [Item(row) for row in rows])

        def _toggle_pause(self, button):
            paused = button.get_active()
            button.set_icon_name("media-playback-start-symbolic" if paused else "media-playback-pause-symbolic")
            button.set_tooltip_text("Riprendi l’attività" if paused else "Metti in pausa")
            self._apply_rows(*self.buffer.set_paused(paused))
            self._update_pending()

        def _update_pending(self):
            if self.buffer.paused:
                count = self.buffer.pending_count
                pending = f"{count} {'nuova' if count == 1 else 'nuove'}" if count else "In pausa"
                fill(self.pending_hint, pending)
            else:
                fill(self.pending_hint, "")

        def _receive_journal(self, rows, count):
            if rows:
                self._apply_rows(*self.buffer.push(rows))
                self._update_pending()
            if self.journal_count != count:
                self.journal_count = count
                self._update_status()

        def _notify_changed(self, action, value):
            action.set_state(value)
            self.notify = value.get_boolean()

        def _tell(self, agents, now):
            """Desktop notifications for what must not be missed while the panel is in the background."""
            if self.known_states is None:
                self.known_states = {}
                transitions(self.known_states, agents, now)  # what is already so is not news
                return
            app = self.get_application()
            for what, agent in transitions(self.known_states, agents, now):
                tag = f"{what if what != 'resumed' else 'waiting'}-{agent['key']}"
                if what == "resumed":
                    app.withdraw_notification(tag)
                    continue
                if not self.notify or (what == "finished" and self.is_active()):
                    continue
                where = journal.short_path(agent.get("cwd"))
                if what == "waiting":
                    note = Gio.Notification.new(f"{agent_title(agent)} aspetta te")
                    body = " ".join(str(agent.get("waiting") or "").split())
                    note.set_priority(Gio.NotificationPriority.HIGH)
                else:
                    note = Gio.Notification.new(f"{agent_title(agent)} ha finito")
                    body = " ".join(str(agent.get("prompt") or "").split())
                    body = f"«{body[:140]}»" if body else ""
                note.set_body(" · ".join(filter(None, (body, where))))
                note.set_default_action("app.present")
                app.send_notification(tag, note)

        def _receive_daemon(self, agents, now, snapshot, status):
            self.status = status
            self.agents = ordered_agents(agents)
            if now is not None:
                self._tell(self.agents, now)
            self.agent_time = (now, time.monotonic()) if now is not None else None
            keys = [agent["key"] for agent in self.agents]
            if keys != self.card_order:
                for key in self.cards.keys() - set(keys):
                    self.agent_cards.remove(self.cards.pop(key))
                previous = None
                for agent in self.agents:
                    key = agent["key"]
                    if key not in self.cards:
                        card = AgentCard(agent["kind"] if agent["kind"] in KINDS else "other")
                        card.connect("clicked", lambda _, selected=key: self._select_agent(selected))
                        self.cards[key] = card
                        self.agent_cards.append(card)
                    card = self.cards[key]
                    self.agent_cards.reorder_child_after(card, previous)
                    previous = card
                self.card_order = keys
                if self.agent is not None and self.agent not in self.cards:
                    self._select_agent(None)
            self.empty_agents.set_visible(not keys)
            self._update_timers()
            self._update_hardware(snapshot)
            self._update_status()

        def _update_timers(self):
            now = None
            if self.agent_time is not None:
                timestamp, received = self.agent_time
                now = timestamp + time.monotonic() - received
            for agent in self.agents:
                self.cards[agent["key"]].update(agent, now)
            return GLib.SOURCE_CONTINUE

        def _update_hardware(self, snapshot):
            meters = hardware_meters(snapshot)
            names = [meter.label for meter in meters]
            if names != list(self.hardware_widgets):
                for widget, _, _ in self.hardware_widgets.values():
                    self.hardware.remove(widget.get_parent())
                self.hardware_widgets.clear()
                for name in names:
                    widget = box(True, 0)
                    widget.add_css_class("panel-metric")
                    widget.append(label(name, "dim-label", "panel-compact"))
                    value = label("", "numeric")
                    widget.append(value)
                    bar = Gtk.LevelBar(min_value=0, max_value=1)
                    bar.add_css_class("panel-meter")
                    widget.append(bar)
                    self.hardware.append(widget)
                    self.hardware_widgets[name] = widget, value, bar
            for meter in meters:
                _, value, bar = self.hardware_widgets[meter.label]
                fill(value, meter.text)
                value.set_css_classes(["numeric", "panel-warning"] if meter.warning else ["numeric"])
                if meter.warning:
                    bar.add_css_class("warm")
                else:
                    bar.remove_css_class("warm")
                bar.set_value(meter.fraction)
            self.hardware.set_visible(bool(meters))

        def _update_status(self):
            states = [agent_state(agent)[0] for agent in self.agents]
            count = len(states) - states.count("ended")
            agents = f"{count} {'agente' if count == 1 else 'agenti'}"
            working, waiting = states.count("working"), states.count("waiting")
            diary = self.journal_count
            if diary is None:
                diary = "diario non leggibile"
            else:
                number = f"{diary:,}".replace(",", " ")
                diary = f"diario: {number} {'operazione' if diary == 1 else 'operazioni'} oggi"
            summary = f"{agents} · {working} al lavoro · {waiting} in attesa"
            if self.notice and time.monotonic() < self.notice_until:
                fill(self.status_line, self.notice)
                self.status_line.set_css_classes(["panel-warning", "panel-compact"])
                return
            self.status_line.set_css_classes(["dim-label", "panel-compact"])
            fill(self.status_line, f"{summary} · {diary} · {self.status}")

        def _say(self, text, seconds=8):
            self.notice, self.notice_until = text, time.monotonic() + seconds
            self._update_status()

        def _deliver(self, callback):
            """A function worker threads can call: runs `callback` with the same arguments on the main loop."""

            def emit(*args):
                def update():
                    if not self.stop.is_set():
                        callback(*args)
                    return GLib.SOURCE_REMOVE

                GLib.idle_add(update)

            return emit

        def _start(self, worker, *callbacks):
            thread = threading.Thread(
                target=worker, args=(self.stop, *map(self._deliver, callbacks)), name=worker.__name__, daemon=True
            )
            thread.start()

        def _close(self, *_):
            self.stop.set()
            self.wake_videos.set()
            self.player.close()
            GLib.source_remove(self.tick)
            GLib.source_remove(self.video_tick)
            self._cancel_scroll()
            return False

    def activate(app):
        window = app.get_active_window()
        if window is None:
            css = Gtk.CssProvider()
            css.load_from_string(CSS)
            # Keep the panel's spacing and contrast with desktop themes that style generic widgets.
            Gtk.StyleContext.add_provider_for_display(
                Gdk.Display.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_USER + 1
            )
            window = Panel(app)
        window.present()

    # The demonstration is an application of its own: it can run next to the real panel.
    app = Adw.Application(application_id="local.pcctl.Panel" + (".Demo" if demo else ""))
    app.connect("activate", activate)
    present = Gio.SimpleAction.new("present", None)
    present.connect("activate", lambda *_: app.activate())
    app.add_action(present)
    return app


def main(argv=None):
    parser = argparse.ArgumentParser(prog="pcctl panel", description="Mostra agenti, attività e carico hardware.")
    parser.add_argument("--demo", action="store_true", help="mostra dati dimostrativi")
    args = parser.parse_args(argv)

    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    gi.require_version("Gst", "1.0")
    from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gst, Gtk, Pango

    Gst.init(None)
    return _application(Adw, Gdk, Gio, GLib, GObject, Gst, Gtk, Pango, args.demo).run([])


if __name__ == "__main__":
    sys.exit(main())
