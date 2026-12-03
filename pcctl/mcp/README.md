# MCP server

Line-delimited JSON-RPC over stdio; turns MCP requests into daemon socket calls and returns content blocks.
The HTTP gateway shares its dispatch, tool definitions and view state rather than inheriting its server.

- `configuration`: frozen user and environment settings snapshot.
- `definitions`: tool argument schemas and descriptions.
- `schema_values`: immutable tool-definition models and JSON-compatible views.
- `instructions`: exact instruction texts and optional feedback-mode substitutions.
- `models`: wire types, tool errors and screenshot view mappings.
- `stdio`: session state, line transport and request dispatch.
- `views`: screenshot capture, retained views and coordinate conversion.
- `actions`: action argument translation and post-action feedback.
- `tools`: other desktop, recording and telemetry tools.
- `formatting`: text rendering for tool results.
- `__init__`: compatibility imports.

| Setting | Default | Meaning |
| --- | --- | --- |
| `PCCTL_HEADLESS`, `SANDBOX_DESKTOP` | desktop enabled | Select headless instructions and only performance tools. |
| `PCCTL_FEEDBACK_SCREENSHOT` | user config `feedback_screenshot` (true) | Override post-action screenshot default for one client. |

JSON-RPC notifications produce no answer; batches are dispatched in order. Requests with unknown methods,
invalid JSON or failing handlers retain the legacy error codes. Initialization negotiates the supported
protocol version and names the client for daemon calls. A session remembers the latest 40 screenshot views;
coordinates refer to the supplied view or the latest one unless explicitly using raw monitor pixels. A
post-action screenshot retains the view framing except when a window changes the layout. Performance
change notes are added after tool calls other than `perf`; failure to obtain one does not fail the tool.
