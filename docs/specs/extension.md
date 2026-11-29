# Spec: GNOME Shell extension `pcctl@local`

Part of `pcctl`, a local tool that gives AI coding agents screen/input control on this machine
(Ubuntu 26.04, GNOME Shell 50.1, Wayland). On Wayland, outside processes cannot list windows, focus them or
read the pointer position; this small extension exposes that over D-Bus to the user's own session.
You own ONLY: `extension/pcctl@local/metadata.json`, `extension/pcctl@local/extension.js`,
`tests/test_extension.sh` (optional), `docs/extension-notes.md` (optional). Do not touch anything else in the
repo, and do NOT install/enable the extension into the live session or touch the user's running gnome-shell.

Requirements
- GNOME 50 ESM extension (`export default class ... extends Extension`), `"shell-version": ["48","49","50","51"]`,
  uuid `pcctl@local`, name "pcctl bridge". No UI, no panel item, no settings schema. Must enable/disable cleanly
  (unexport the D-Bus object in `disable()`, no leaked signal handlers/timeouts).
- Export one object on the session bus connection the shell already owns (`Gio.DBus.session`), object path
  `/local/pcctl/Shell`, interface `local.pcctl.Shell`, reachable via bus name `org.gnome.Shell`.
- Every method must be defensive: wrap bodies in try/catch and return an error through D-Bus rather than throwing
  inside the shell. JSON-returning methods return a JSON string.

Interface
```
Version            readonly property u   (start at 1)
ListWindows()      -> s   JSON array, top of stack FIRST, of
   {id (MetaWindow.get_id()), title, wm_class, wm_class_instance, app_id (Shell.WindowTracker app id or null),
    pid, x, y, width, height (frame rect, stage coordinates), monitor (index), workspace (index or -1 if on all),
    focused, minimized, maximized, fullscreen, above, skip_taskbar, type ("normal","dialog",...)}
   Include normal windows, dialogs, modal dialogs, utility windows; exclude override-redirect/DESKTOP/DOCK types.
GetState()         -> s   JSON {version, focused_window_id (or null), pointer:[x,y], pointer_mods (uint),
    layout: {index, id, short_name, sources:[{index,id,type,short_name}]}   // current keyboard input source,
    workspace: {index, count}, overview (bool), locked (bool, screen shield), 
    monitors:[{index,x,y,width,height,scale,primary}], shell_version}
ActivateWindow(u id)                 -> b   // unminimize if needed, switch workspace, Main.activateWindow
CloseWindow(u id)                    -> b   // delete() with current time
MoveResizeWindow(u id, i x, i y, i width, i height) -> b   // unmaximize/unfullscreen first; any value of -1 keeps the current one
SetWindowState(u id, s action)       -> b   // minimize|unminimize|maximize|unmaximize|fullscreen|unfullscreen|above|unabove|
                                            // monitor:<index>|workspace:<index>
SetLayout(u index)                   -> b   // activate keyboard input source by index
```
Methods return false (not an error) when the window id does not exist.

Notes for GNOME 50: `Meta.Window.maximize()/unmaximize()` signatures and `get_maximized()` changed across
48-50 (e.g. `is_maximized()`, `set_maximize_flags`, `Meta.MaximizeFlags`); write code that feature-detects and
works on 50.1 for sure. Input sources: `imports`-free ESM path is
`resource:///org/gnome/shell/ui/status/keyboard.js` → `getInputSourceManager()`. Screen lock:
`Main.screenShield?.locked`. Pointer: `global.get_pointer()`.

Testing — important
The extension cannot be loaded into the live Wayland session without the user logging out, and you must not
disturb the live session. Test it in an isolated nested/headless shell instead, e.g.
`dbus-run-session -- gnome-shell --headless --wayland --virtual-monitor 1280x720` (GNOME 50 may need
`--devkit`/`mutter-dev-bin` instead; `sudo -n` works on this machine if you need a package, but prefer not to
install things — ask yourself whether headless works first). Use a throw-away `XDG_DATA_HOME`/`XDG_CONFIG_HOME`
/`HOME`-independent setup where possible so the nested shell loads the extension from a temp dir, and use
`GSETTINGS_BACKEND=memory` (or a temp dconf profile) so you do NOT modify the user's real dconf
(`org.gnome.shell enabled-extensions` of the real session must be left untouched). Always run the nested shell
under `timeout` and make sure no nested gnome-shell process is left running when you finish
(verify with `pgrep -a gnome-shell`; the live session's shell is the one owned by the session — never kill it:
identify your nested one by its PID/parent, not by name). In the nested shell, call every D-Bus method with
`gdbus call` (launch a simple GTK app, e.g. `python3 -c` with Gtk4, as a Wayland client of the nested
compositor to have a window to list/activate/move/close) and record the real outputs in your summary.
If you truly cannot get a nested shell to run, say so explicitly and at least syntax-check with
`gjs -m`-compatible tooling; do not claim it was tested.

Finish with a short summary: what was tested and how, real sample outputs, and any GNOME 50 API quirks.

## Addendum (version 2): the "agent at work" band

```
SetOverlay(s options) -> b   // JSON {visible, color: "#rrggbb", ttl_ms (100..600000, default 8000),
                             //       capture_visible (default false)}
```
Draws a line and glow in `color` along the edges of every monitor, on the stage above everything, without
taking input, until `visible: false` arrives or `ttl_ms` passes without another call. Unless `capture_visible`
is set, the band is painted only while a monitor is being painted (the first paint after the stage's
`paint-view` signal), so it is absent from screenshots and from screen casts that repaint the stage. Do not
tell the two apart by `paintContext.get_framebuffer()`: version 2 did, and the JavaScript reference to each
capture's one-off framebuffer kept its texture alive until the next garbage collection (gigabytes of video
memory in seconds while a screen cast was running). `GetState()` gained
`overlay: {visible, color, capture_visible}`; `Version` is 3. A running shell keeps the extension code it loaded at login, so a new version becomes active
at the next logout/login.

## Addendum (version 4): the band on some monitors only

`SetOverlay` takes one more optional key: `"monitors": [[x, y], [x, y, "#rrggbb"], ...]`, the origin on the
desktop (logical pixels, as in `GetState().monitors`) of each monitor to frame, with the colour for that monitor
when it differs from `color`. Without the key every monitor is framed, as before. `GetState().overlay` gains
`monitors`: the `[x, y, colour]` of the monitors framed right now. A monitor named that does not exist is
ignored; when the layout changes the frames are rebuilt and the same choice is applied again.
