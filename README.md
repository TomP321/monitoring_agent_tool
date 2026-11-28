# pcctl

Eyes, hands and hardware awareness for AI coding agents (Claude Code, Codex, anything that speaks MCP or can
run a shell command) on this GNOME/Wayland desktop.

- **Screen**: instant screenshots of any monitor or zoomed region, downscaled so models read coordinates 1:1.
- **Input**: click, double click, drag, scroll, key combos, text typed in the active keyboard layout.
- **Feedback**: every action returns a screenshot taken after the screen settled.
- **Windows / clipboard**: list, focus, move, close windows; read and write the clipboard.
- **Performance**: CPU, RAM, swap, GPU, VRAM, temperatures, top processes; substantial changes are pushed to
  the agent automatically.
- **Always there**: registration in Claude Code and Codex repairs itself after updates and reinstalls.

No pip, no Node, no root: system Python 3 with PyGObject (part of the GNOME desktop) and nothing else.

## Use

Agents get an MCP server named `pc` with the tools `screenshot`, `click`, `move`, `drag`, `scroll`, `type`,
`key`, `actions`, `clipboard`, `windows`, `perf`. From a shell the same features are `pcctl <command>`:

```
pcctl screenshot -o /tmp/s.png        pcctl click 1200 640           pcctl type 'ciao è €' --enter
pcctl key ctrl+shift+t                pcctl scroll down 5            pcctl drag 100 100 600 400
pcctl windows                         pcctl clipboard get            pcctl perf --watch
pcctl doctor      # health of every layer        pcctl ensure     # install / repair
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
                                     └─ pcctl@local GNOME Shell extension (D-Bus) ── windows, pointer, layout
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
- `extension/pcctl@local` is a ~280-line GNOME Shell extension with no UI. It only answers D-Bus calls from
  your own session. Without it everything works except `windows` (the keyboard layout is then read from the
  accessibility tree).

## Persistence

`pcctl ensure` (idempotent) installs and repairs:

| What | Where |
|---|---|
| command | `~/.local/bin/pcctl` → this checkout |
| daemon, config watcher, timer | `~/.config/systemd/user/pcctl*.{service,path,timer}` |
| Claude Code | `mcpServers.pc` in `~/.claude.json`; `mcp__pc` allowed + 3 hooks in `~/.claude/settings.json`; note in `~/.claude/CLAUDE.md` |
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
Restart with `systemctl --user restart pcctld`.

## Logs and control

- `journalctl --user -u pcctld -f` — daemon log
- `~/.local/state/pcctl/actions.log` — every input action, with the client that asked for it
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
python3 tests/isolated_ensure_test.py "$(mktemp -d)"     # registration logic against a throw-away HOME
pcctl selftest                                           # live end-to-end checks
```
