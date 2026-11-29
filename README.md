# pcctl

Eyes, hands and hardware awareness for AI coding agents (Claude Code, Codex, anything that speaks MCP or can
run a shell command) on this GNOME/Wayland desktop.

- **Screen**: instant screenshots of any monitor or zoomed region, downscaled so models read coordinates 1:1.
- **Video**: record a monitor to a WebM file while working, and get stills out of the recording.
- **Input**: click, double click, drag, scroll, key combos, text typed in the active keyboard layout.
- **Feedback**: every action returns a screenshot taken after the screen settled.
- **Windows / clipboard**: list, focus, move, close windows; read and write the clipboard.
- **Performance**: CPU, RAM, swap, GPU, VRAM, temperatures, top processes; substantial changes are pushed to
  the agent automatically.
- **Visible**: while an agent watches or controls the desktop a coloured band frames every monitor
  (orange = Claude, grey = Codex, blue = any other agent).
- **Accountable**: every operation is written to an activity journal, with the agent that asked for it and the
  window it landed in; `pcctl log` shows it, filters it, follows it live.
- **Always there**: registration in Claude Code and Codex repairs itself after updates and reinstalls.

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
pcctl log -f      # watch what agents are doing    pcctl log --summary --since 7d
pcctl record start -t 30          pcctl record stop              pcctl record frames video.webm -n 8
pcctl selftest    # 18 end-to-end checks in a temporary full-screen window (takes the mouse for ~10 s)
```

`pcctl --help` lists everything. Coordinates on the command line are pixels of the chosen monitor
(`-m`, default 0 = primary) or desktop coordinates with `--global`. MCP coordinates are pixels of the last
screenshot image (a "view"); `region` zooms into an area at native resolution.

## How it works

```
Claude Code ─┐                       ┌─ Mutter RemoteDesktop + ScreenCast (D-Bus) ── screen, mouse, keyboard,
Codex ───────┼─ pcctl mcp (stdio) ─┐ │                                               clipboard
shell/script ┴─ pcctl <command> ───┴─┤ pcctld  (systemd user service, Unix socket)
hooks ───────── pcctl hook ──────────┤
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

### The band

`pcctl/overlay.py` decides when, the extension draws: a thin line and a soft glow along the edges of every
monitor, above everything (full-screen windows included), never taking input.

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
pcctl record stop | status            end it (prints file, duration, size) | what is running, where files go
pcctl record frames demo.webm -n 8    8 stills spread over a recording, as JPEG files
```

Agents have the same thing as the `record` tool: `action=start` returns at once, they keep working with the
other tools, `action=stop` ends it and returns the file. An agent cannot play a video, so `stop` takes
`frames=N` (and there is `action=frames` for later) to get N stills spread over the recording.

- `pcctl/recorder.py`: each recording has its own Mutter ScreenCast stream, independent of the
  screenshot/input session, encoded with what the stock GNOME desktop ships (VP8 in WebM, the format of
  GNOME's own recorder; no ffmpeg, no extra packages). The pointer is in the picture, sound is not recorded.
- Frames are produced when the screen changes (at most `record_fps`, at least one per second): a still desktop
  takes a few tens of kB per second and hardly any CPU, a monitor full of moving video about 1 MB per second
  and half a core.
- Files go to `<Videos>/pcctl/screen-<date>-<time>-m<monitor>.webm` unless a path is given; an existing file is
  never overwritten. One recording per monitor at a time.
- A recording ends when asked, after `seconds`, after `record_max_s` (default 1800) if nobody stops it, when
  less than 300 MB are left on the disk, or when the daemon stops. The file is finalised (duration, seek
  index) in every case.
- While an agent's recording runs the band stays on, also after the agent's turn has ended, and GNOME shows
  its orange screen-sharing indicator. Start and stop are in the activity journal with file, duration and size.
- Settings: `record_dir`, `record_fps` (30), `record_max_s` (1800), `record_max_side` (0 = native),
  `record_quantizer` (30; lower = sharper and bigger, GNOME uses 17).

## Activity journal

The daemon is the only door to the screen, the pointer, the keyboard, the clipboard and the windows, so it is
where everything is recorded, whoever asks: the MCP server of Claude Code or Codex, the `pcctl` command, a
script talking to the socket. One JSON line per operation goes to `~/.local/state/pcctl/activity.jsonl`
(mode 600; rotated at `journal_max_mb`, `journal_keep` old files kept):

```
pcctl log                          the latest 40 operations
pcctl log -f                       follow live
pcctl log -a --since today         what was done to the desktop today (no screenshots / lists / clipboard reads)
pcctl log --summary --since 7d     one block per agent session: when, how many operations, in which applications
pcctl log --agent codex -e         Codex operations that failed        (also --op, --until, -g TEXT, -n N)
pcctl log --json --since 1h | jq 'select(.op == "type") | .d.text'
```

```
21:16:46  claude:131910  click at 150,320  · firefox — Mozilla Firefox
21:16:51  codex:118388   type "ciao\n"  · org.gnome.Terminal — Terminal
21:16:53  codex:118388   window close: "New Tab" [Google-chrome]
21:16:55  manual         click at 99999,99999 on monitor 7  ✗ monitor index 7 out of range (0..1)
```

- **What**: screenshots (monitor, region, size), screen recordings (start, stop, file), every input step (click, move, drag, scroll, key, typed text),
  clipboard reads (kind and size only) and writes, window actions and lists, session open/close/release.
  Failed operations are recorded with their error. Telemetry and hooks are not desktop use and are left out.
- **Who**: `agent` and `key` (`claude:<pid of the agent process>`; one key = one agent session), its working
  directory (`cwd`), the client name and the peer `pid` as the kernel reports it. A client that does not say
  who it is gets identified by the daemon from its process tree; `manual` = no agent behind the command.
- **Where**: `focus` is the focused window, taken before keyboard input (where the keys went) and after
  pointer input (what the click focused). It needs the shell extension.
- Coordinates are real pixels of the monitor, not of the downscaled image the agent saw.
- Typed and clipboard text is stored (first 500 characters): set `"journal_text": false` to keep only its
  length, `"journal": false` to switch the journal off.
- It is a record, not a lock: it lives in your home, so a process running as you could edit or delete it.

## Persistence

`pcctl ensure` (idempotent) installs and repairs:

| What | Where |
|---|---|
| command | `~/.local/bin/pcctl` → this checkout |
| daemon, config watcher, timer | `~/.config/systemd/user/pcctl*.{service,path,timer}` |
| Claude Code | `mcpServers.pc` in `~/.claude.json`; `mcp__pc` allowed + 4 hooks in `~/.claude/settings.json`; note in `~/.claude/CLAUDE.md` |
| Codex | `[mcp_servers.pc]` block in `~/.codex/config.toml`; `~/.codex/hooks.json`; note in `~/.codex/AGENTS.md` |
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
The band: `"overlay": false` switches it off, `"overlay_hold_s": 45`, `"overlay_colors": {"codex": "#7A7A7A"}`
(keys `claude`, `codex`, `other`), `"overlay_in_screenshots": true` lets agents see it.
Restart with `systemctl --user restart pcctld`.

## Logs and control

- `journalctl --user -u pcctld -f` — daemon log
- `pcctl log` — the activity journal (see above); `~/.local/state/pcctl/actions.log` is the plain-text log
  written by versions before the journal and is no longer updated
- `pcctl session close` — drop the desktop session now; `pcctl session release` — release any held key/button
- `systemctl --user stop pcctld` — stop everything (agents restart it on next use; `disable` to prevent that)

## Uninstall

```
systemctl --user disable --now pcctld.service pcctl-ensure.path pcctl-ensure.timer
rm ~/.config/systemd/user/pcctl* ~/.local/bin/pcctl ~/.local/share/gnome-shell/extensions/pcctl@local
claude mcp remove pc -s user ; codex mcp remove pc
```
then delete the `pcctl` hooks/permission from `~/.claude/settings.json`, `~/.codex/hooks.json`, and the marked
blocks from `CLAUDE.md` / `AGENTS.md`.

## Tests

```
python3 -m unittest tests.test_perf                      # performance sampler (17 tests)
python3 -m unittest tests.test_overlay                   # band state machine, agent detection (18 tests)
python3 -m unittest tests.test_journal                   # activity journal: writing, rotation, filters (20 tests)
python3 -m unittest tests.test_recorder                  # screen recorder: files, limits, bookkeeping (12 tests)
python3 tests/isolated_ensure_test.py "$(mktemp -d)"     # registration logic against a throw-away HOME
pcctl selftest                                           # live end-to-end checks
```
