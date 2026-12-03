# Agent state

Updates the daemon's live agent state from journal entries, tool call starts and ends, and process scans.
The daemon supplies the snapshot to the CLI and panel; rendering accepts the historical JSON snapshot.

- `models`: typed agent, call and tracker context records.
- `operations`: state transitions, process refresh and snapshot encoding.
- `state`: tracker constructor and compatibility methods.
- `rendering`: text output for the agents command.
- `__init__`: compatibility imports.

There are no environment settings. The default scan interval is two seconds, exited agents are held for
120 seconds, and tool calls in progress expire after six hours. Concurrent tool calls are keyed by call id;
the latest in-progress call is shown. The tracker lock serializes updates and snapshots. It discards stale
process identities after journal replay, including reused process IDs, and clears calls whose completion is
unknown. A prompt in the middle of a turn preserves existing calls; an automatic harness prompt does not
replace an existing user prompt. The idle notification is not a permission block.

Snapshots preserve the field order and names documented in the [panel specification](../../docs/specs/panel.md).
