# Desktop

Screen capture, pointer/keyboard injection and clipboard through Mutter's RemoteDesktop/ScreenCast D-Bus API.

This is the same API gnome-remote-desktop uses: no portal prompt, no root, layout-aware key injection.
One session is shared by every client of the daemon; it is opened lazily and closed when idle, so GNOME's
orange "screen is being shared / controlled" indicator is visible exactly while an agent is looking or acting.

- `models`: typed monitor geometry and capture state, typed session record, constants.
- `state`: desktop state and compatibility methods for the daemon and recorder.
- `bus`: synchronous D-Bus calls and schema lookup.
- `layout`: monitor enumeration, selection and global-to-local coordinates.
- `session`: opening, capture pipelines, idle cleanup and compositor close signals.
- `capture`: pixbuf conversion, caching, stable-frame waiting, region and size limits.
- `pointer`: motion, button/key primitives, retry and held-input cleanup.
- `keyboard`: shortcuts, layout-aware text and clipboard paste.
- `clipboard`: selection ownership and bounded descriptor I/O.

The daemon calls the desktop with settings from the configuration snapshot. The recorder opens independent
streams. The state lock serializes session changes, and the input lock covers complete guarded operations.
The capture condition protects the latest sample; the conversion lock serializes use of a monitor's
converter and cached pixbuf. A static fullscreen window can leave the stream silent, so a short-lived
area stream supplies a first sample when necessary. The initial virtual-pointer wiggle prevents the
first click from falling into Mutter's device-switch gap. Click spacing preserves toolkit double-click
counting; when the active keyboard layout cannot be determined, only keys available in every layout are
trusted. Selection transfer uses a separate worker and holds the session longer while owning the clipboard.
Schema lookup checks availability first because Gio aborts on an absent schema.
PyGObject is loaded only at the point of use; its bus, variants, samples, pixbufs and callbacks use Any
where no stubs are available. The remaining published types are ordinary Python records and wire dictionaries.
