# Activity journal

Append-only JSON lines of desktop requests and agent hook events, independent of the daemon reader.
The daemon, offline hooks and gateway append records; the log command, panel and sandbox monitor read them.

## Modules

- `common`: wire entry type, categories, path abbreviation and colors.
- `writing`: writer state, append, rotation and warning suppression.
- `requests`: convert daemon request arguments and results into operation details.
- `reading`: discover rotated files, parse entries, follow and non-blocking tail.
- `filters`: time parsing and filter predicates.
- `rendering`: individual operation descriptions and day headers.
- `summary`: typed activity runs with counts and summary rendering.
- `command`: log command and output modes.
- `__init__`: compatibility imports used by other packages.

## Settings and formats

The default file is `$XDG_STATE_HOME/pcctl/activity.jsonl` (normally `~/.local/state/pcctl/activity.jsonl`).
Configuration keys: `journal` (true), `journal_text` (true), `journal_max_mb` (5, decimal MB), and
`journal_keep` (4 rotated copies). Typed or clipboard text is clipped at 500 characters.

Entries are JSON objects with epoch `t`, `op`, optional `time`, `agent`, `key`, `cwd`, `client`,
`pid`, `req`, `d`, `ms`, `focus` and `err`; additional fields are retained. The writer uses
compact UTF-8 JSON with insertion order and a terminating newline, and creates the file mode 0600.
The reader skips malformed lines and lines without a numeric timestamp or operation.

- The writer lock covers rotation and the append. Files have suffixes `.1`, `.2` and so on, newest first;
  the reader returns oldest first. A failed append warns only once until a successful write.
- Keyboard input is associated with the focused window before the operation; pointer input with the window
  afterward. Successful recording stops are written when the daemon finalizes the recording, not by the request.
- Observation and lifecycle operations do not count as acts. Lifecycle operations do not count as work in
  summaries; prompts have a separate count. A gap of 900 seconds starts a new activity run.
- Follow and tail retain the open inode through rotation. Follow opens and compares the replacement inode
  before draining the old file, so another rotation cannot replace the file it decided to read.
  Incomplete lines are buffered until the next poll.
- The ordinary log prints the latest 40 operations unless a period, summary or explicit limit is supplied.
