# Panel: one window to follow the agents

`pcctl panel` opens a GTK 4 / libadwaita window that shows, live, which AI agents (Claude Code, Codex) are
running on this PC, what each one is doing right now, the stream of what they did, and the hardware load.
It only reads: it never sends input, never captures the screen.

Deliverables: `pcctl/panel.py` (the whole panel) and `tests/test_panel.py` (unit tests of the logic that does
not need a display). Do not edit any other file: the CLI entry, the launcher and the README are wired
separately. No new dependencies: Python 3 standard library and PyGObject (`Gtk 4.0`, `Adw 1`, both installed).

## Entry point

```python
def main(argv=None) -> int      # runs the Adw.Application, returns its exit status
```

- Application id `local.pcctl.Panel`, single instance: a second `pcctl panel` presents the existing window.
- Window title "Agenti", default size about 1180×760, usable down to 760×480.
- Everything that talks to the daemon or reads files happens off the main thread or in short non-blocking
  polls; a stopped daemon must never freeze or crash the window (show "demone non raggiungibile" in the
  status line and keep retrying).
- User-facing text of the window is Italian (the user's language). Activity lines come from
  `journal.describe()` and stay as they are (English).
- Follows the system light/dark preference (libadwaita does it; do not hard-code backgrounds).

## Data sources (already implemented, use them, do not reimplement)

```python
from pcctl import journal, configuration as config
from pcctl.client import Client, DaemonError, DaemonUnavailable

c = Client("panel", autostart=True, timeout=3.0)
c.call("agents")                                   # live state of every agent, see below
c.call("perf", kind="snapshot", text=False)["snapshot"]   # hardware, see pcctl/perf.py (PerfSampler.snapshot)
journal.collect(limit=400)                         # newest 400 entries, oldest first
journal.Tailer().poll()                            # non-blocking: entries appended since the last poll
journal.describe(e)  journal.who(e)  journal.category(e)  journal.short_path(p)
```

`Client` is blocking and not thread-safe: use one client from one worker thread (or one per thread).
The daemon may be an older build that does not know `agents` (`DaemonError: unknown method`): treat it like
"no data" and say so in the status line.

### `agents` result

```json
{"now": 1795960000.0, "agents": [{
  "key": "claude:16511",            "kind": "claude",        "pid": 16511,   "alive": true,
  "parent": null,                   "cwd": "/home/me/project",
  "model": "gpt-6.2-sol",           "session": "3077b39d-4268-…",
  "state": "working",               "state_t": 1795959900.0,
  "started": 1795950000.0,          "seen": 1795959990.0,
  "prompt": "fix the failing test", "turn_t": 1795959900.0,
  "current": {"op": "shell", "text": "$ npm test", "t": 1795959985.0},
  "last": {"op": "edit", "text": "edit ~/project/a.py (+3 −1)", "t": 1795959980.0, "err": false},
  "waiting": null,                  "desktop": false,
  "counts": {"shell": 12, "file": 4, "desktop": 30, "look": 41, "other": 2, "errors": 1}
}]}
```

- `kind`: `claude`, `codex` or `other`. `parent`: key of the agent that launched this one (Codex started by
  Claude), or null. Any field except `key`, `kind`, `state`, `counts` may be null or missing.
- `state`: `working` (a turn is in progress), `waiting` (it needs the user: `waiting` holds the message, e.g.
  a permission request), `idle` (turn finished, waiting for a prompt), `unknown` (process found, no event
  seen yet). `state_t` = since when. `seen` = time of the last sign of life.
- `current`: the tool call running right now (null between calls); `last`: the last finished one.
- `desktop`: true while this agent is watching or controlling the screen (the coloured band is on).
- `alive: false`: the process is gone; the daemon keeps it listed for a short while.
- All times are epoch seconds; compare with `now` from the same reply, not with the local clock.

### Journal entries

One dict per operation: `t` (epoch), `agent` (`claude`/`codex`/`other`, absent = manual), `key`, `cwd`, `op`,
`d` (details), optional `ms`, `err`, `focus` (`{"title", "app"}`). `journal.describe(e)` turns it into text,
`journal.category(e)` into one of `desktop`, `shell`, `file`, `look`, `agent`, `other`. Examples of text:

```
$ npm test (exit 1)                      edit ~/project/a.py (+3 −1)        click at 150,320
read ~/project/README.md                 prompt "fix the failing test"      turn finished: "Done."
screenshot monitor 0 → 1430×804 px       waiting for the user: Claude needs your permission to use Bash
```

## Layout

```
┌ header bar: "Agenti" ·························· [search] [⏸ pause] [menu] ┐
│ hardware strip:  CPU 12% ▁▂▃  52°C │ RAM 4.1/30 GB │ GPU 3% │ VRAM 1.4/12 GB │ 45°C │
├───────────────────────────────┬─────────────────────────────────────────┤
│ AGENTS (cards, scrollable)    │ ACTIVITY  [Tutto][Desktop][Comandi][File][Errori]      │
│ ● Claude · 16511   AL LAVORO  │ 14:02:11 claude:16511  $ npm test (exit 1)             │
│   ~/project                   │ 14:02:09 claude:16511  edit ~/project/a.py (+3 −1)     │
│   ▶ $ npm test          0:42  │ 14:01:55 codex:10746   click at 150,320 · firefox      │
│   "fix the failing test"      │ …                                                       │
│   12 comandi · 4 file · 30 desktop · 1 errore                                           │
│ ● Codex · 10746    FERMO      │                                                         │
├───────────────────────────────┴─────────────────────────────────────────┤
│ status line: 2 agenti · 1 al lavoro · diario: 1 204 operazioni oggi                      │
└───────────────────────────────────────────────────────────────────────────┘
```

- **Hardware strip**: CPU % (+ temperature), RAM used/total, GPU %, VRAM used/total, GPU temperature, each
  with a small level bar; a value turns warning-coloured above 85 %, or 80 °C. Refresh every 2 s. Hide what the
  snapshot does not contain (a PC without GPU).
- **Agent cards**: one per agent, ordered: waiting, working, idle, unknown; then by `seen` descending.
  - colour dot per kind: claude `#D97757`, codex `#8E8E93`, other `#4A90D9` (same as the band and the journal);
  - title "Claude · 16511" / "Codex · 10746", and "avviato da claude:16511" when `parent` is set;
  - state badge: "AL LAVORO" (accent), "ASPETTA TE" (warning colour, the card stands out: this is the state
    the user must not miss), "FERMO" (dim), "—" for unknown; plus how long ("da 3 min");
  - a small screen icon when `desktop` is true ("sta usando lo schermo");
  - `cwd` shortened with `~`; model when known;
  - the running tool call with a live elapsed timer (`▶ $ npm test  0:42`), otherwise the last one, dimmed,
    with a ✗ when it failed; the waiting message when waiting;
  - the prompt of the current turn, one or two lines, ellipsized;
  - counters: comandi, file, desktop, errori (only the non-zero ones);
  - a working agent silent for more than 5 minutes with no running tool shows "nessun segnale da 6 min";
  - `alive: false` → dimmed, badge "TERMINATO".
  - Clicking a card filters the activity list to that agent; clicking it again (or a "tutti" control) removes
    the filter. The selected card is visibly selected.
  - No agents: a placeholder ("Nessun agente in esecuzione").
- **Activity list**: newest at the bottom, auto-scrolls while the view is at the bottom, stops following when
  the user scrolls up, resumes when back at the bottom. Time, who (coloured by kind), description, the
  focused window dimmed (`· app — title`), failed operations with their error in the error colour.
  A date separator when the day changes. Keeps at most 2000 rows in memory. Starts with the newest 400
  entries of the journal, then appends live through `Tailer` (poll about every 400 ms).
  - Filter chips (toggle group, one active): Tutto, Desktop, Comandi, File, Errori. "Tutto" hides nothing.
    Desktop = category `desktop`; Comandi = `shell`; File = `file`; Errori = entries with `err`.
  - A toggle "Mostra letture" (default off) for category `look` (screenshots, reads, searches): they are the
    bulk of the entries and mostly noise; when off they are hidden in "Tutto" as well.
  - Search field: case-insensitive substring over who + description + focus + error.
  - Pause button: stops appending (entries keep being collected and appear on resume, with a "N nuove" hint).
  - Selecting a row shows its details below the list or in a popover: full command / text, working
    directory, duration, error, time with date. Text is selectable (copying a command must be easy).
- **Status line**: number of agents and how many working / waiting, journal path on hover, daemon state.

Use a `Gtk.ListView`/`ColumnView` with a `Gio.ListStore` + `Gtk.FilterListModel` (or an equally efficient
approach): the list must stay smooth with 2000 rows and bursts of 50 entries per second.

## Structure and tests

Keep the logic that can be tested without a display in plain functions/classes with no Gtk import at module
import time being required for them (import Gtk lazily inside `main()`/UI builders, so `tests/test_panel.py`
runs headless with `python3 -m unittest tests.test_panel`):

- ordering of agents, state labels and "da 3 min" / "0:42" formatting;
- entry → row model (time text, who, description, colour class, searchable text);
- filter predicate (chip + look toggle + agent + search);
- the bounded buffer (2000 rows, pause/resume with pending count);
- hardware strip values from a perf snapshot (take a real one from the running daemon to build fixtures).

Style: match the rest of `pcctl/` (line length ≤ 115, docstring at the top of the module, no type-annotation
ceremony, comments only where the reason is not obvious). The existing test suites must still pass:
`python3 -m unittest discover -s tests -p 'test_*.py'`.

## Checking your work

The daemon RPC `agents` may not exist yet while you work (it is being written in parallel): build and test
the panel against a fake data provider first (a `--demo` flag that feeds plausible agents and entries is
welcome and should stay), then try the real daemon. Launch the real window and look at it with
`pcctl screenshot` (and zoomed regions) in both light and dark style; fix what looks wrong: alignment,
clipped text, contrast. Do not use the mouse or keyboard outside the panel's own window, and close the
windows you opened when you are done. Report what you verified and what you could not.

## Recordings page (added after the first version)

The header bar switches the right-hand side between "Attività" and "Registrazioni". The second page lists
the screen recordings that exist (`pcctl/videos.py`: video files of the recordings folder joined with the
journal's `record` entries, newest first: when, which agent session, monitor, picture size, codec, duration,
size; "● in registrazione" for one still being written) and plays the selected one in the window through
GStreamer `playbin` + `gtk4paintablesink` (GTK's own media backend is not installed here): play/pause,
seek bar, position / duration, and buttons to open it in the default video player, show it in the file
manager, move it to the trash (after confirmation; refused while it is being recorded). Selecting an agent
card and the search field filter this list too. Playback pauses when the page is left.
