# Tasks

Task messages and inputs become an agent turn in a durable folder; the gateway returns the agent's response
and produced files. The command `pcctl task-run` runs a turn in a launcher-managed worker.

- `configuration`: task root, launcher and subscription observation locations.
- `models`: task and turn models, preserving omitted fields and field order on disk.
- `storage`: task IDs, input filenames, metadata and atomic writes.
- `execution`: command construction, turn creation and detached or launcher-managed execution.
- `launcher`: authenticated launcher HTTP requests.
- `results`: turn output, subscription limits, state and task listing.
- `files`: returned file inventory, inline MCP content and download links.
- `__init__`: compatibility imports for the gateway and CLI.

| Setting | Default | Meaning |
| --- | --- | --- |
| `PCCTL_TASK_LAUNCHER` | empty | Launcher HTTP URL; empty means run locally. |
| `PCCTL_TASK_LAUNCHER_TOKEN_FILE` | empty | File containing the launcher token. |

The folder is `~/work/tasks/<id>/`, where IDs have a timestamp and four hex digits. `in/` contains message
attachments, `out/` contains returned files, `task.json` is rewritten atomically and `turn-N.*` retains each
prompt, stream, errors, exit code and optional final message. The exit file is written by the shell after the
agent has finished. Claude resumes its stored session; Codex records a thread ID from its first response.
A locally launched task survives a gateway restart: its turn records the PID and `pid_start` (Linux process
start time in clock ticks since boot). Both must match; if the start time cannot be read the turn is lost,
unless the exit file already exists. Older turns without `pid_start` retain the PID-only check.
A remote task is lost only after the launcher confirms
the matching execution is no longer running and the exit file remains absent.

The first and last Claude rate-limit observations are written once per turn to
`~/.local/state/sandbox/limits.jsonl`. Inline files are limited to 8 MiB each and 24 MiB per answer; larger
ones are returned as links. Images may also appear as image blocks. Existing unknown metadata fields are retained.
