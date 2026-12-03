# Task view

Displays a Claude stream-json or Codex JSON event stream from a task folder in a terminal, an optional window,
or an asciicast recording. The task executor calls `open_window` and the CLI calls `main`.

- `rendering`: event and output formatting.
- `following`: read the task header and follow the turn stream until the exit file appears.
- `casting`: terminal recording in asciicast v2 format.
- `windows`: optional GTK 3/VTE window and detached view launch.
- `command`: command-line argument parsing and mode selection.
- `__init__`: compatibility imports.

Config keys: `task_window` (false, true or "maximized"), `task_window_linger_s` (20),
`task_window_font_pt` (13), and `task_cast` (false). The cast location is
`~/Videos/pcctl/terminal/<task>-turnN.cast`, which the monitor knows about. The cast uses a 120×40 terminal,
records each stdout write with its time and translates line breaks to terminal line endings.
A broken or unknown event does not stop the view. The window invokes the command directly rather than through
a terminal application that depends on systemd. A display or recording failure must not fail a task.
