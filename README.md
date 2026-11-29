# pcctl

Eyes, hands and hardware awareness for AI coding agents (Claude Code, Codex, OpenCode, anything that speaks MCP
or can run a shell command) on this GNOME/Wayland desktop.

- **Screen**: instant screenshots of any monitor or zoomed region, downscaled so models read coordinates 1:1.
- **Video**: record a monitor to a WebM or MP4 (H.264) file while working, and get stills out of the recording.
- **Input**: click, double click, drag, scroll, key combos, text typed in the active keyboard layout.
- **Feedback**: every action returns a screenshot taken after the screen settled.
- **Windows / clipboard**: list, focus, move, close windows; read and write the clipboard.
- **Performance**: CPU, RAM, swap, GPU, VRAM, temperatures, top processes; substantial changes are pushed to
  the agent automatically.
- **Visible**: while an agent watches or controls a monitor a coloured band frames that monitor, and only that
  one (orange = Claude, grey = Codex, green = OpenCode, blue = any other agent).
- **Out of your way**: agents work on the monitor set aside for them (the second one, unless told otherwise);
  the primary monitor stays yours.
- **Accountable**: everything an agent does is written to an activity journal: what it did to the desktop, and
  also the shell commands it ran, the files it changed, what it read and searched, the prompts it received.
  `pcctl log` shows it, filters it, follows it live.
- **Watchable**: `pcctl agents` and the panel (`pcctl panel`, "Agenti" in the applications menu) show which
  agents are running, which one is working, idle or waiting for you, and what each is doing right now.
- **Always there**: registration in Claude Code, Codex and OpenCode repairs itself after updates and reinstalls.

No pip, no Node, no root: system Python 3 with PyGObject (part of the GNOME desktop) and nothing else.

## Use

Agents get an MCP server named `pc` with the tools `screenshot`, `record`, `click`, `move`, `drag`, `scroll`, `type`,
`key`, `actions`, `clipboard`, `windows`, `perf`. From a shell the same features are `pcctl <command>`:

```
pcctl screenshot -o /tmp/s.png        pcctl click 1200 640           pcctl type 'ciao è €' --enter
pcctl key ctrl+shift+t                pcctl scroll down 5            pcctl drag 100 100 600 400
pcctl windows                         pcctl clipboard get            pcctl perf --watch
pcctl doctor      # health of every layer        pcctl ensure     # install / repair
pcctl overlay show codex -s 8     # preview the "agent at work" band     pcctl overlay status
pcctl agents -w   # who is running, on what       pcctl panel      # the same in a window, with the live stream
pcctl log -f      # watch what agents are doing    pcctl log --summary --since 7d
pcctl record start -t 30 [--mp4]  pcctl record stop              pcctl record frames video.webm -n 8
pcctl selftest    # 18 end-to-end checks in a temporary full-screen window (takes the mouse for ~10 s)
```

`pcctl --help` lists everything. Coordinates on the command line are pixels of the chosen monitor
(`-m`; without it, the agents' monitor, see below) or desktop coordinates with `--global`. MCP coordinates are pixels of the last
screenshot image (a "view"); `region` zooms into an area at native resolution.

## How it works

```
Claude Code ─┐                       ┌─ Mutter RemoteDesktop + ScreenCast (D-Bus) ── screen, mouse, keyboard,
Codex ───────┼─ pcctl mcp (stdio) ─┐ │                                               clipboard
shell/script ┴─ pcctl <command> ───┴─┤ pcctld  (systemd user service, Unix socket)
hooks ───────── pcctl hook ──────────┤   ├─ activity journal (JSON lines) ── pcctl log
panel ───────── pcctl panel ─────────┤   └─ live state of the agents ────── pcctl agents, the panel
                                     ├─ /proc, hwmon, NVML ── performance sampler, change detection
                                     └─ pcctl@local GNOME Shell extension (D-Bus) ── windows, pointer, layout,
                                                                                    "agent at work" band
```

- `pcctl/desktop.py` talks to Mutter's own remote-desktop API (what gnome-remote-desktop uses): no portal
  prompt, keys are injected as keysyms so the active layout is respected. One session is shared by all
  clients, opened on demand and closed after `idle_close_s` (default 180 s). While it is open GNOME shows its
  orange "screen shared / remote controlled" indicator: that is your cue that an agent is looking or acting.
- Frames come from PipeWire through GStreamer and are only converted when a screenshot is requested.
- Text the layout cannot produce (emoji, other scripts) is delivered through the clipboard and a paste
  shortcut (`paste_keys`, default ctrl+v; terminals need ctrl+shift+v).
- `pcctl/perf.py` samples every 2 s. Each client has its own baseline; a note is produced only when smoothed
  values move substantially (RAM ±2 GB, VRAM ±1 GB, CPU ±25 points, GPU ±50 points, temperatures ±15 °C, or crossing
  85/90/95 % and 80/90 °C). Notes reach agents appended to MCP tool results and through hooks
  (`SessionStart`, `UserPromptSubmit`, `PostToolUse`).
- `extension/pcctl@local` is a small GNOME Shell extension whose only UI is the band. It only answers D-Bus
  calls from your own session. Without it everything works except `windows` and the band (the keyboard layout
  is then read from the accessibility tree).

### The agents' monitor

An agent that does not name a monitor gets `default_monitor` (configuration; default `1`, the second monitor,
falling back to the primary where there is only one): screenshots, recordings and coordinates all go there,
from the MCP tools and from the command line alike. The note in the agents' instruction files and the MCP
server tell them to work there and to move the windows they need onto it (`windows` with `monitor:N`), so the
primary monitor stays the user's. Naming another monitor (`monitor: 0`, `-m 0`) still works: it is a
preference, not a fence.

The pointer jumps to where an agent moves or clicks. `move` with `duration_ms` (`pcctl move X Y -d MS`) glides
it there along a straight line, eased at both ends, about 120 positions a second, starting from where the
pointer really is: for when a person should see it travel.

### The band

`pcctl/overlay.py` decides when and where, the extension draws: a thin line and a soft glow along the edges of
the monitors in use, above everything (full-screen windows included), never taking input.

- **Where**: the monitor an agent captures, records or points at. What is not tied to a monitor (the keyboard,
  the clipboard, a window action) counts for the monitor the agent used last, or for its default one. A monitor
  the agent has stopped using loses the band after `overlay_hold_s`; two agents on two monitors each get their
  own colour. An extension older than version 4 cannot frame one monitor: with it (until the next
  logout/login after an update) every monitor is framed, as before.

- **On** the moment an agent captures the screen, injects input, touches the clipboard or acts on a window.
  The colour is the agent's: `pcctl/agent.py` finds the nearest `claude` / `codex` ancestor of the MCP server
  or shell command that made the request. A command you type yourself has no agent behind it and no band.
- **Stays on** while that agent keeps working: further pc use, or any tool call (its `PostToolUse` hook).
- **Off** when the agent's turn ends (`Stop` hook), when you send it a new prompt, or after `overlay_hold_s`
  (45 s) without a sign of life, e.g. when you interrupt it.
- **Not in screenshots**: the extension paints it only when a monitor is being painted, not when the stage
  is painted for a capture, so what pcctl hands to agents (and GNOME's own screenshots) does not contain it.
- **Fail-safe**: the shell removes a band that is not refreshed for 8 s, so a dead daemon cannot leave it on.

## Screen recording

```
pcctl record start                    record the primary monitor until `pcctl record stop` (or the time limit)
pcctl record start -m 1 -t 30 --wait  record monitor 1 for 30 seconds, return when the file is ready
pcctl record start -o demo.webm --max-side 1280 --fps 15
pcctl record start -o demo.mp4        MP4 (H.264): plays everywhere, the one to share     (or --mp4)
pcctl record stop | status            end it (prints file, duration, size) | what is running, where files go
pcctl record list                     the recordings on disk: when, by which agent session, how long
pcctl record frames demo.webm -n 8    8 stills spread over a recording, as JPEG files
```

Agents have the same thing as the `record` tool: `action=start` returns at once, they keep working with the
other tools, `action=stop` ends it and returns the file. An agent cannot play a video, so `stop` takes
`frames=N` (and there is `action=frames` for later) to get N stills spread over the recording.

- `pcctl/recorder.py`: each recording has its own Mutter ScreenCast stream, independent of the
  screenshot/input session, encoded with what the stock GNOME desktop ships (VP8 in WebM, the format of
  GNOME's own recorder; no ffmpeg, no extra packages). The pointer is in the picture, sound is not recorded.
- **MP4**: a `.mp4` name, `--mp4` / `format=mp4`, or `"record_format": "mp4"` as the default. H.264 is encoded
  by the graphics card when it can (NVIDIA `nvh264enc`: next to no CPU), by OpenH264 otherwise
  (`record_h264_encoder`: `auto`, `nvenc`, `openh264`); quality is `record_h264_qp` (23; lower = sharper and
  bigger). The index of the file is kept up to date every second while recording, so an MP4 cut short by a
  crash still plays. Nothing to install: both encoders come with the GStreamer plugins of the desktop.
- Frames are produced when the screen changes (at most `record_fps`, at least one per second): a still desktop
  takes a few tens of kB per second and hardly any CPU, a monitor full of moving video about 1 MB per second
  and half a core.
- Files go to `<Videos>/pcctl/screen-<date>-<time>-m<monitor>.webm` (or `.mp4`) unless a path is given; an existing file is
  never overwritten. One recording per monitor at a time.
- A recording ends when asked, after `seconds`, after `record_max_s` (default 1800) if nobody stops it, when
  less than 300 MB are left on the disk, or when the daemon stops. The file is finalised (duration, seek
  index) in every case.
- While an agent's recording runs the band stays on, also after the agent's turn has ended, and GNOME shows
  its orange screen-sharing indicator. Start and stop are in the activity journal with file, duration and size.
- Settings: `record_dir`, `record_format` (`webm`), `record_fps` (30), `record_max_s` (1800), `record_max_side`
  (0 = native), `record_quantizer` (WebM: 30; lower = sharper and bigger, GNOME uses 17), `record_h264_qp` (MP4).

## Activity journal

Two sources, one file. The daemon is the only door to the screen, the pointer, the keyboard, the clipboard and
the windows, so it records every use of them, whoever asks: the MCP server of Claude Code or Codex, the `pcctl`
command, a script talking to the socket. Everything else an agent does goes through its own tools, and the
agent's hooks report it (`pcctl/activity.py`): the command it ran, the file it changed, the prompt it got.
One JSON line per operation goes to `~/.local/state/pcctl/activity.jsonl` (mode 600; rotated at
`journal_max_mb`, `journal_keep` old files kept):

```
pcctl log                          the latest 40 operations
pcctl log -f                       follow live
pcctl log -a --since today         what changed something today (no screenshots, lists, reads, searches, prompts)
pcctl log -k shell,file --since 2h commands run and files changed (kinds: desktop, shell, file, look, agent, other)
pcctl log --summary --since 7d     one block per agent session: when, how much, which files, which applications
pcctl log --agent codex -e         Codex operations that failed        (also --op, --until, -g TEXT, -n N)
pcctl log --json --since 1h | jq 'select(.op == "shell") | .d.cmd'
```

```
21:16:40  claude:131910  prompt "fix the failing import test"
21:16:44  claude:131910  $ python3 -m unittest tests.test_import (exit 1)  ✗ AssertionError: 3 != 4
21:16:46  claude:131910  edit ~/project/importer.py (+3 −1)
21:16:51  codex:118388   type "ciao\n"  · org.gnome.Terminal — Terminal
21:16:53  codex:118388   window close: "New Tab" [Google-chrome]
21:16:55  manual         click at 99999,99999 on monitor 7  ✗ monitor index 7 out of range (0..1)
21:17:02  claude:131910  turn finished: "The import test passes now."
```

- **What, on the desktop**: screenshots (monitor, region, size), screen recordings (start, stop, file), every
  input step (click, move, drag, scroll, key, typed text), clipboard reads (kind and size only) and writes,
  window actions and lists, session open/close/release. Failed operations are recorded with their error.
- **What, everywhere else** (from the hooks): shell commands (with exit code and error when they fail, and
  how long they took), file changes (path, lines added and removed; every file of a Codex patch), files read,
  searches, web fetches and searches, subagents, any other tool by name; and what happens to the agent:
  the prompts it receives, the end of each turn with its last message, session start and end, the moments it
  stops to wait for you (a permission request). What looks like a credential in a command or a prompt
  (tokens, `password=...`, `Authorization:` headers, passwords in URLs) is blanked before it is written.
- **Limits**: a hook reports a tool call, not its effects: a file changed by a shell command (`sed -i`,
  a build) appears as that command, not as a file change. Codex does not say whether a command failed, and
  runs a hook only after you approved it once (`/hooks` in Codex; `pcctl doctor` lists the ones still
  waiting): until then its calls are recorded when they end, not shown while they run. An agent started
  with hooks disabled, or one pcctl does not know, leaves only its desktop use.
- **OpenCode** runs its sessions in one background server (`opencode serve --service`): that process is the
  agent pcctl lists, whatever the number of sessions it serves, and a session in another folder shows up as
  the same agent working there. Its plugin is loaded when the server starts (`opencode service restart`
  after `pcctl ensure` installed it). The pcctl tools reach its model through OpenCode's Code Mode
  (`tools.pc.screenshot(...)` inside its `execute` tool); what they do is recorded by the daemon as usual.
  It is registered with `PCCTL_FEEDBACK_SCREENSHOT=0`: its actions answer with a line of text and it gets a
  picture when it asks for one, because a local model reads its whole conversation again on every turn once
  a picture is in it. The variable works for any client (`1` forces the screenshots on).
- **Who**: `agent` and `key` (`claude:<pid of the agent process>`; one key = one agent session), its working
  directory (`cwd`), the client name and the peer `pid` as the kernel reports it. A client that does not say
  who it is gets identified by the daemon from its process tree; `manual` = no agent behind the command.
- **Where**: `focus` is the focused window, taken before keyboard input (where the keys went) and after
  pointer input (what the click focused). It needs the shell extension.
- Coordinates are real pixels of the monitor, not of the downscaled image the agent saw.
- Typed and clipboard text, commands and prompts are stored (first 500 characters): set `"journal_text": false`
  to keep only their length, `"journal_tools": false` to record desktop use only, `"journal": false` to switch
  the journal off.
- It is a record, not a lock: it lives in your home, so a process running as you could edit or delete it.

## Agents and the panel

The daemon keeps the live state of every agent (`pcctl/agents.py`), built from the same events that feed the
journal plus the tool calls that are starting, and checked against the running processes: an agent is listed
as soon as its process exists, even before it reports anything, and disappears two minutes after it exits.

```
$ pcctl agents            (-w refreshes every second, --json for scripts)
claude:16511   WAITING FOR YOU for 1 min  ~/project
    Claude needs your permission to use Bash
    task  fix the tests that fail after the catalogue migration
    12 commands, 4 file changes, 1 failed
codex:22119    working for 3 min  ~/project · gpt-6.2-sol · started by claude:16511 · using the screen
    now   $ npm test -- --watch  (42 s)
    7 commands, 30 desktop actions
```

- **States**: `working` (a turn is in progress: from a prompt, or any tool call, to the end of the turn),
  `waiting` (the agent stopped to ask you something: it will not go on by itself), `idle` (turn finished),
  `no news yet` (the process is there but has not reported since the daemon started).
- **Now / last**: the tool call in progress, with its age (needs the `PreToolUse` hook), else the last one.
- **Started by**: an agent launched by another one (Codex run by Claude Code) names its parent.

`pcctl panel` (or "Agenti" in the applications menu) is the same in a window, `pcctl/panel.py`, GTK 4 /
libadwaita, read-only: the hardware load on top, one card per agent on the left (the one waiting for you
stands out), the live activity stream on the right with filters (desktop, commands, files, errors, one
agent, free text) and the details of the selected operation. The second page, "Registrazioni", lists the
screen recordings that exist (`pcctl/videos.py`: the video files of the recordings folder, joined with what the
journal knows: which agent session recorded each, when, which monitor, for how long) and plays the selected
one inside the window, MP4 and WebM alike (GStreamer `playbin` into the GTK 4 paintable sink), with buttons
to open it in the video player, show it in the file manager or move it to the trash. While it is open (also in the background) it
sends a desktop notification when an agent stops to wait for you, withdrawn when the agent goes on, and when
a turn longer than a minute ends; the window menu switches them off. `pcctl panel --demo` shows it with
made-up data.

## Persistence

`pcctl ensure` (idempotent) installs and repairs:

| What | Where |
|---|---|
| command | `~/.local/bin/pcctl` → this checkout |
| daemon, config watcher, timer | `~/.config/systemd/user/pcctl*.{service,path,timer}` |
| Claude Code | `mcpServers.pc` in `~/.claude.json`; `mcp__pc` allowed + 8 hooks in `~/.claude/settings.json` (session start/end, prompt, before and after each tool call, failed tool call, notification, stop); note in `~/.claude/CLAUDE.md` |
| Codex | `[mcp_servers.pc]` block in `~/.codex/config.toml`; 6 hooks in `~/.codex/hooks.json` (approve them once with `/hooks`); note in `~/.codex/AGENTS.md` |
| OpenCode (2.x) | `mcp.servers.pc` in `~/.config/opencode/opencode.json`; the plugin `~/.config/opencode/plugins/pcctl.js` (OpenCode has plugins where the others have hooks: it reports prompts, tool calls, permission requests and the end of turns); note in `~/.config/opencode/AGENTS.md` |
| panel launcher | `~/.local/share/applications/local.pcctl.Panel.desktop` |
| GNOME extension | `~/.local/share/gnome-shell/extensions/pcctl@local` (symlink), enabled |

`pcctl-ensure.path` re-runs it whenever one of the agents' config files is created or rewritten, and
`pcctl-ensure.timer` at login and every 30 minutes, so an update, reinstall or reset of either agent is
healed within seconds. Nothing of pcctl lives inside `~/.claude` or `~/.codex` except those entries. Files
that are not valid JSON/TOML are reported and left untouched; the Codex config is validated with `codex`
itself and rolled back if rejected. The originals of the edited files were saved once in
`~/.local/state/pcctl/original-configs/`.

## Settings

Optional `~/.config/pcctl/config.json` (defaults in `pcctl/config.py`), e.g.
`{"idle_close_s": 600, "max_side": 1280, "feedback_screenshot": false, "disable_animations": true}`.
`"default_monitor": 0` (or a connector such as `"DP-3"`) changes the monitor agents work on.
The band: `"overlay": false` switches it off, `"overlay_hold_s": 45`, `"overlay_colors": {"codex": "#7A7A7A"}`
(keys `claude`, `codex`, `other`), `"overlay_in_screenshots": true` lets agents see it.
Restart with `systemctl --user restart pcctld`.

## Logs and control

- `journalctl --user -u pcctld -f` — daemon log
- `pcctl log` — the activity journal (see above); `~/.local/state/pcctl/actions.log` is the plain-text log
  written by versions before the journal and is no longer updated
- `pcctl session close` — drop the desktop session now; `pcctl session release` — release any held key/button
- `systemctl --user stop pcctld` — stop everything (agents restart it on next use; `disable` to prevent that)

## Extras

`extras/opencode-strata/` holds a launcher that is not part of pcctl: it makes `opencode` start the local
model server (Strata) with a loading bar and stop it again when OpenCode closes. See its README.

## Uninstall

```
systemctl --user disable --now pcctld.service pcctl-ensure.path pcctl-ensure.timer
rm ~/.config/systemd/user/pcctl* ~/.local/bin/pcctl ~/.local/share/gnome-shell/extensions/pcctl@local
rm ~/.local/share/applications/local.pcctl.Panel.desktop
claude mcp remove pc -s user ; codex mcp remove pc
rm ~/.config/opencode/plugins/pcctl.js      # and the "pc" entry under mcp.servers in ~/.config/opencode/opencode.json
```
then delete the `pcctl` hooks/permission from `~/.claude/settings.json`, `~/.codex/hooks.json`, and the marked
blocks from `CLAUDE.md` / `AGENTS.md`.

## Tests

```
python3 -m unittest tests.test_perf                      # performance sampler (17 tests)
python3 -m unittest tests.test_overlay                   # band state machine, agent detection (18 tests)
python3 -m unittest tests.test_journal                   # activity journal: writing, rotation, filters
python3 -m unittest tests.test_activity                  # what hooks report, redaction, live state of the agents
python3 -m unittest tests.test_recorder                  # screen recorder: files, formats, limits, bookkeeping
python3 -m unittest tests.test_panel                     # panel logic that needs no display
python3 -m unittest tests.test_videos                    # the list of recordings
python3 tests/isolated_ensure_test.py "$(mktemp -d)"     # registration logic against a throw-away HOME
pcctl selftest                                           # live end-to-end checks
```
