"""Command help and usage examples."""

EPILOG = """\
examples:
  pcctl screenshot -o /tmp/s.png             capture the agents' monitor (downscaled for models)
  pcctl move 900 500 -d 1500                 glide the pointer there in a second and a half
  pcctl screenshot -m 1 --native -o s.png    second monitor at native resolution
  pcctl click 1200 640 -m 0                  click at pixel (1200,640) of monitor 0
  pcctl click 3000 500 --global              ...or at desktop coordinates spanning all monitors
  pcctl type 'ciao è €' --enter              type text in the active layout
  pcctl key ctrl+shift+t alt+1               press shortcuts in sequence
  pcctl scroll down 5 --at 800 600
  pcctl drag 100 100 600 400
  pcctl windows                              list windows (needs the GNOME extension, active after re-login)
  pcctl windows focus --match firefox
  pcctl clipboard get | pcctl clipboard set 'text'
  pcctl perf [--watch] [--json]              CPU / RAM / GPU / VRAM / temperatures / top processes
  pcctl overlay show codex -s 8              preview the "agent at work" band (orange Claude, grey Codex,
                                             blue any other agent)
  pcctl record start -t 20 [--mp4] | stop    record a monitor to a WebM or MP4 video (see `pcctl record -h`)
  pcctl agents [-w]                          the agents running now: working / waiting for you / idle, and on what
  pcctl panel                                the same, live, in a window: agents, activity stream, hardware load
  pcctl log [-f] [--since 2h] [--summary]    what agents did on this PC: commands, file changes, desktop use
  pcctl status | pcctl doctor                health of daemon, session, registration in Claude Code and Codex
  pcctl ensure                               (re)install everything: daemon, MCP registration, hooks, extension

Coordinates are pixels of the chosen monitor (-m; default: the monitor set aside for agents, "default_monitor"
in the configuration, normally the second one) unless --global is given.
MCP clients get the same features as tools named screenshot, record, click, move, drag, scroll, type, key,
actions, clipboard, windows and perf (server name: pc)."""


RECORD_EPILOG = """\
examples:
  pcctl record start                    record the agents' monitor until `pcctl record stop` (or the time limit)
  pcctl record start -m 1 -t 30 --wait  record monitor 1 for 30 seconds and return when the file is ready
  pcctl record start -o demo.webm --max-side 1280 --fps 15      smaller, lighter video
  pcctl record start -o demo.mp4        MP4 (H.264) instead of WebM: plays everywhere, easy to share
  pcctl record start --mp4 -t 20        the same, in the default folder
  pcctl record stop                     end it: prints the file, its duration and size
  pcctl record status                   what is being recorded, what was recorded lately, where files go
  pcctl record list                     the recordings on disk: when, by which agent session, how long
  pcctl record frames demo.webm -n 8    8 stills spread over a recording, as JPEG files

Files are WebM (VP8) or MP4 (H.264, encoded by the graphics card when it can), by default in <Videos>/pcctl;
"record_format": "mp4" in ~/.config/pcctl/config.json makes MP4 the default. Only what changes on screen is
encoded, so a still screen costs almost nothing. A recording nobody stops ends by itself after "record_max_s"
(default 1800 s)."""

LOG_EPILOG = """\
examples:
  pcctl log                          the latest 40 operations
  pcctl log -f                       watch live what agents are doing
  pcctl log -a --since today         everything that changed something today (no screenshots, reads, prompts)
  pcctl log -k shell,file --since 2h commands run and files changed in the last two hours
  pcctl log --summary --since 7d     sessions of the last week: who, when, how much, in which applications
  pcctl log --agent codex -e         operations by Codex that failed
  pcctl log -g firefox --since 2h    whatever touched Firefox in the last two hours
  pcctl log --json --since 1h | jq 'select(.op == "type") | .d.text'

Each line: time, who (agent:pid of the agent process, or "manual" for a command no agent ran), what, the
focused window, and the error if it failed. Desktop use is recorded by the daemon, everything else (shell
commands, file changes, reads, searches, prompts, end of turns) is reported by the agents' hooks.
Settings in ~/.config/pcctl/config.json: "journal_text": false keeps only the length of typed text, commands
and prompts; "journal_tools": false records desktop use only; "journal": false switches the journal off."""
