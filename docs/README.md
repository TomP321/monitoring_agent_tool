# pcctl: how it works

[Main page](../README.md) · specifications: [panel](specs/panel.md), [extension](specs/extension.md), [performance notes](specs/perf.md)

## Commands

```
pcctl screenshot -o /tmp/s.png        pcctl click 1200 640           pcctl type 'ciao è €' --enter
pcctl key ctrl+shift+t                pcctl scroll down 5            pcctl drag 100 100 600 400
pcctl move 800 400 -d 600             pcctl windows                  pcctl clipboard get
pcctl perf --watch                    pcctl agents -w                pcctl panel
pcctl log -f                          pcctl log --summary --since 7d
pcctl record start -t 30 --mp4        pcctl record stop              pcctl record frames video.webm -n 8
pcctl doctor                          pcctl ensure                   pcctl selftest
```

Coordinates are pixels of the chosen monitor (`-m N`; default: the agents' monitor) or of the desktop with
`--global`. Agents get the same as MCP tools of the server `pc`: `screenshot`, `record`, `click`, `move`, `drag`,
`scroll`, `type`, `key`, `actions`, `clipboard`, `windows`, `perf`; their coordinates are pixels of the last screenshot.

## How it works

```
Claude Code ─┐                       ┌─ Mutter RemoteDesktop + ScreenCast (D-Bus) ── screen, mouse, keyboard, clipboard
Codex ───────┼─ pcctl mcp (stdio) ─┐ │
shell/script ┴─ pcctl <command> ───┴─┤ pcctld  (systemd user service, Unix socket)
hooks ───────── pcctl hook ──────────┤   ├─ activity journal ── pcctl log
panel ───────── pcctl panel ─────────┤   └─ live state of the agents ── pcctl agents, the panel
                                     ├─ /proc, hwmon, NVML ── performance sampler
                                     └─ pcctl@local GNOME Shell extension ── windows, pointer, layout, the band
```

- [`desktop/`](../pcctl/desktop/README.md): Mutter's own remote-desktop API, no portal prompt; keys go as keysyms, so
  the active layout is respected. One session for all clients, closed after `idle_close_s` (180 s).
- Every input action answers with a screenshot taken after the screen settled.
- [`perf/`](../pcctl/perf/README.md): samples every 2 s; an agent is told only when values move substantially.
- No pip, no Node, no root: the system Python 3 with PyGObject.

### The agents' monitor

An agent that names no monitor works on `default_monitor` (1 = the second; the primary when there is one only),
so the primary stays the user's. Naming another one still works: a preference, not a fence.

### The band

A coloured line around the monitor an agent is watching or controlling (orange = Claude, grey = Codex, blue =
other). On at the first capture or input, off when the turn ends or after `overlay_hold_s` (45 s) of silence;
never in screenshots; removed by the shell if the daemon dies. Source: [`overlay/`](../pcctl/overlay/README.md),
[`extension/`](../extension).

## Screen recording

```
pcctl record start [-m 1] [-t 30] [--wait] [-o demo.mp4] [--max-side 1280] [--fps 15]
pcctl record stop | status | list          pcctl record frames demo.webm -n 8
```

WebM (VP8) or MP4 (H.264: the graphics card's encoder when there is one, OpenH264 otherwise); nothing to
install. Files in `<Videos>/pcctl/`. A recording ends when asked, after `-t`, after `record_max_s` (1800), or
when the disk is nearly full; the file is always finalised. Agents get stills with `frames`.
Source: [`recorder/`](../pcctl/recorder/README.md).

## Activity journal

```
pcctl log                            the latest 40 operations        pcctl log -f              live
pcctl log -a --since today           only what changed something     pcctl log -k shell,file --since 2h
pcctl log --summary --since 7d       one block per agent session     pcctl log --agent codex -e      failures
pcctl log --json --since 1h | jq 'select(.op == "shell") | .d.cmd'
```

One JSON line per operation in `~/.local/state/pcctl/activity.jsonl`, from two sources:

- the daemon, for every use of screen, pointer, keyboard, clipboard and windows, whoever asks;
- the agents' hooks, for the rest: commands (exit code, duration), file changes, reads, searches, prompts, end
  of turns, permission requests. What looks like a credential is blanked.

Limits: a hook reports a tool call, not its effects (`sed -i` appears as a command, not as a file change). It is
a record, not a lock: it lives in your home. Source: [`journal/`](../pcctl/journal/README.md), [`activity.py`](../pcctl/activity.py).

## Agents and the panel

`pcctl agents` lists every running agent: `working`, `waiting` (it asked you something), `idle`; what it is doing
now, and who started it. `pcctl panel` is the same in a window, with the live stream, the recordings, and a
notification when an agent waits for you. Source: [`agents/`](../pcctl/agents/README.md), [`panel/`](../pcctl/panel/README.md).

## Persistence

`pcctl ensure` installs and repairs; a systemd path unit and a timer re-run it when an agent's configuration
is rewritten, so updates and reinstalls heal within seconds.

| What | Where |
|---|---|
| command | `~/.local/bin/pcctl` → this checkout |
| daemon, watcher, timer | `~/.config/systemd/user/pcctl*.{service,path,timer}` |
| Claude Code | `mcpServers.pc` in `~/.claude.json`; permission and 8 hooks in `~/.claude/settings.json`; note in `~/.claude/CLAUDE.md` |
| Codex | `[mcp_servers.pc]` in `~/.codex/config.toml`; 6 hooks in `~/.codex/hooks.json` (approve once with `/hooks`); note in `~/.codex/AGENTS.md` |
| panel launcher, extension | `~/.local/share/applications/`, `~/.local/share/gnome-shell/extensions/pcctl@local` |

Source: [`ensure/`](../pcctl/ensure/README.md).

## Settings

`~/.config/pcctl/config.json`; every key with its default is in [`configuration_values.py`](../pcctl/configuration_values.py). For example
`{"default_monitor": 0, "idle_close_s": 600, "overlay": false, "journal_text": false, "record_format": "mp4"}`.
Apply with `systemctl --user restart pcctld`.

## Logs, control, uninstall

```
journalctl --user -u pcctld -f            pcctl session close | release          systemctl --user stop pcctld
pcctl uninstall --check                   # what would be removed
pcctl uninstall                           # the reverse of ensure
```

`uninstall` removes the daemon, the registration, hooks and notes in Claude Code and Codex, the extension link,
the panel launcher and the command, and nothing else in those files. The sources, `~/.config/pcctl` and the
journal in `~/.local/state/pcctl` stay.

## Tests

```
make check                                               # what CI runs: lint and the unit tests (no desktop needed)
make test-ensure                                         # registration against a throw-away HOME
pcctl selftest                                           # live end-to-end checks
```
