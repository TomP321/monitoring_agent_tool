# Overlay

The coloured band around the screen that tells the user an agent is watching or controlling the desktop.

The band itself is drawn by the `pcctl@local` GNOME Shell extension; this module decides when, on which
monitors and in which colour. An agent becomes "active" the moment it captures the screen or injects input,
stays active while it keeps giving signs of life (further pc use, or any tool call reported by its hooks), and
stops being active when its turn ends (Stop / next prompt hook) or after `overlay_hold_s` of silence. Only the
monitors the agent is using are framed: the one it captures, records or points at (what is not tied to a
monitor, such as the keyboard or the clipboard, counts for the monitor it used last, or for the default one).
A monitor it has stopped using loses the band after `overlay_hold_s`. The extension hides the band by itself
when it is not refreshed, so a crashed daemon can never leave it on screen.

- `models`: immutable defaults and typed agent activity.
- `state`: overlay state and compatibility entry points.
- `operations`: activity, expiration, placement and shell refresh.

The user configuration keys are `overlay`, `overlay_hold_s`, `overlay_colors` and `overlay_in_screenshots`.
The shell calls use JSON via D-Bus. The lock protects activity and the last sent state. Gio and GLib are loaded only when refreshing the band;
the existing shell bus protocol is the boundary. The extension refresh interval is two seconds and the shell
expires a band after eight seconds. Version 2 keeps the band in screenshots to avoid its capture leak, and
version 4 adds per-monitor placement. A missing monitor falls back to framing all monitors.
