# pcctl

Desktop control, telemetry and an activity journal for local and sandbox coding agents.
The command and MCP server accept agent requests; the daemon implements desktop operations, and the journal records them.

The checkout [launcher](../bin/pcctl) invokes the command or the lightweight hook entry point. The sandbox
image copies the entire package. The monitor reads the journal without starting the daemon.

## Modules

- `configuration`: frozen settings snapshot and mapping view for legacy callers.
- `configuration_values`: standard-library reader shared with the lightweight hook entry point.
- `agent`: process ancestry and agent identity; hooks use the nearest named ancestor, scans prefer already reported identities.
- [agents](agents/README.md): live agent tracker and snapshot rendering.
- `activity`: agent hook payloads, redaction and journal operations.
- `client`: JSON line requests to the Unix socket and daemon startup on demand.
- [journal](journal/README.md): writing, reading, filtering and displaying activity.
- `hook`: the agent hook entry point, with offline journaling if the daemon is unavailable.
- `keys`: input names, modifiers and keysyms; consults optional Gdk for uncommon names and Unicode.
- `shell`: GNOME Shell extension client.
- `videos`: recording inventory and metadata derived from journal entries.
- [mcp](mcp/README.md), [gateway](gateway/README.md): stdio and remote HTTP transports.
- [tasks](tasks/README.md), [taskview](taskview/README.md), [sessionlog](sessionlog/README.md): remote tasks, transcript display and session records.
- [cli](cli/README.md): command parsing, dispatch and presentation.
- [overlay](overlay/README.md): agent indicator activity, colours and monitor placement.
- [perf](perf/README.md): Linux telemetry, threshold comparisons, history and formatting.
- [recorder](recorder/README.md): recording lifecycle, paths, pipeline and still frames.
- `desktop_libraries`: optional GStreamer and GdkPixbuf loading.
- `selftest`, `testwin`: live fixture window and event-log test, with GTK and pixbuf loaded only at use.
- [ensure](ensure/README.md): installation, repair, removal and health checking.
- [desktop](desktop/README.md): compositor session, capture, input and clipboard.
- [daemon](daemon/README.md): Unix socket transport, keymap, RPC dispatch and journal attribution.
- [panel](panel/README.md): GTK activity, agents, telemetry and recordings window.

## Settings and interfaces

The user configuration is `$XDG_CONFIG_HOME/pcctl/config.json` (default `~/.config/pcctl/config.json`).
The Unix socket is `$XDG_RUNTIME_DIR/pcctl/daemon.sock` (default `/run/user/<uid>/pcctl/daemon.sock`).
State is under `$XDG_STATE_HOME/pcctl` (default `~/.local/state/pcctl`). User values override only
known keys. A missing file uses defaults; a malformed file adds the legacy `_config_error` field.
The configuration snapshot exposes a read-only mapping for desktop modules that still index settings.
The hook uses the same lightweight JSON/settings reader rather than loading dataclasses, pathlib or
typing on each tool event. It resolves paths once and only loads the daemon client on session start
when recovery is needed.

| User config key | Default | Meaning |
| --- | --- | --- |
| `max_side`, `max_pixels` | 1568, 1,150,000 | Screenshot downscaling limits; model coordinates match the image. |
| `png_max_bytes`, `jpeg_quality` | 900,000, 88 | Automatic JPEG threshold and quality. |
| `settle_ms`, `quiet_ms`, `stable_max_ms` | 250, 180, 1800 | Input feedback settle/stability waits and cap. |
| `idle_close_s`, `clipboard_hold_s` | 180, 900 | Close idle Mutter sessions; longer hold while owning the clipboard. |
| `capture_fps`, `disable_animations` | 30, false | Capture rate and temporary disabling of GNOME animations. |
| `key_delay_ms`, `pointer_glide_ms` | 6, 0 | Keyboard delay and optional pointer glide; zero jumps directly. |
| `task_window`, `task_window_linger_s`, `task_window_font_pt`, `task_cast` | false, 20, 13, false | Optional task window (true or "maximized"), linger, font and terminal recording. |
| `perf_interval_s`, `perf_alert_min_interval_s`, `perf_thresholds` | 2.0, 20, {} | Telemetry sampling, alert interval and custom thresholds. |
| `feedback_screenshot`, `default_monitor` | true, 1 | Post-action image and agents' monitor; index or connector; fall back to primary. |
| `overlay`, `overlay_hold_s`, `overlay_colors`, `overlay_in_screenshots` | true, 45, {}, false | Agent band, silence timeout, custom colors and visibility in images. |
| `journal`, `journal_text`, `journal_tools` | true, true, true | Record activities, text instead of just lengths, and non-desktop hook events. |
| `journal_max_mb`, `journal_keep` | 5, 4 | Decimal MB rotation threshold and retained copies. |
| `record_dir`, `record_format` | empty, webm | Default localized Videos/pcctl folder and WebM/MP4 choice. |
| `record_h264_encoder`, `record_h264_qp` | auto, 23 | Automatic GPU H.264 encoder or OpenH264 fallback; quality 10–45, lower is better. |
| `record_fps`, `record_max_s`, `record_max_side`, `record_quantizer` | 30, 1800, 0, 30 | Recording rate, mandatory duration cap, size limit (zero means native) and VP8 quality (4–63, lower is better). |

- Client requests carry `id`, `method`, and `params` in that order, followed by a newline.
  Responses carry `result` or `error`. The client attaches its identity to the designated methods and
  retries once after a disconnect or malformed response, but never retries a timeout.
- Hooks must not interrupt the agent: the hot path uses the standard library, short socket timeouts, and
  no daemon autostart except for session start. If the daemon cannot be contacted, completed operations are
  recorded locally instead. Session-start prints instructions and optional hardware load; prompt prints
  performance changes, post-tool returns additionalContext JSON, and other lifecycle events print nothing.
  Hooks always return zero. The optional state-directory `hook-dump/` folder enables trace and input capture.
  Pre-tool reports a start but the offline fallback never journals an unfinished call.
- The live selftest uses a temporary full-screen fixture on the requested monitor. The test window
  accepts `PCCTL_TESTWIN_SPIN` (unset by default) to keep producing frames for diagnostics.
- Gdk is imported only when the built-in keysym table does not resolve the key. Without Gdk Unicode
  codepoints use the X keysym Unicode encoding. Shortcuts with alphabetic final keys use the lower-case
  keysym unless Shift was explicitly requested.

For command examples, configuration options and desktop architecture see the [user guide](../docs/README.md).
