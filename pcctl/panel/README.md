# Agent panel

GTK window displaying live agents, their activity, hardware readings and recorded videos.
The CLI launches it; background workers consume the daemon, journal and recording library;
the application delivers their results to the GTK main loop.

- `common`, `agents`: time and agent labels, ordering and notifications.
- `activity`: journal row rendering, filters and bounded pause-aware buffer.
- `hardware`: CPU, memory, GPU and temperature meters.
- `video_rows`: recording list identity, filtering and timestamp display.
- `workers`: daemon polling, journal tail, recording inventory.
- `demo`: fixed demonstration samples.
- `style`: historical panel CSS.
- `widgets`: GTK module bindings and widget construction.
- `cards`: GTK agent summary button.
- `player`: GStreamer playback state and operations.
- `view_types`: typed panel state and GTK callback boundary.
- `window`: window layout, header and background-worker lifecycle.
- `activity_view`, `activity_updates`: activity pane, filters, scrolling and queue updates.
- `video_view`, `video_actions`: recording list, viewer and playback/file callbacks.
- `agent_view`: agent card updates, notifications, hardware and status line.
- `application`: GTK subclasses and delegate callbacks.
- `command`: arguments and lazy GTK loading.

The daemon is polled each second and telemetry every other poll. Journal tailing retains the open inode,
drops the overlapping prefix of initial history, and updates the day's count. Paused rows are limited
to 2,000, keeping the newest rows while displaying the full pending count. Viewport movement uses the
after-paint callback so list trimming does not fight GTK's scroll anchoring. Selecting a detail stops
automatic following. The recording inventory refreshes every three seconds or when woken; changes
retain the active video selection when possible. The integrated player uses the GTK paintable sink
and stops playback on leaving the videos page. A video being recorded cannot be trashed from the panel.
Notifications cover newly waiting agents and completed turns lasting at least a minute; existing state
on initial connection is not news. A demo uses a separate application id.
User settings are read once at launch for the default recording directory. PyGObject module objects
are loaded only in the command; the `GtkObject` boundary alias represents unstubbed widgets, GStreamer
objects and GTK callbacks. Ordinary view state and pure rendering functions have explicit types.
