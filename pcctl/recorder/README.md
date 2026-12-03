# Recorder

Screen recording: a monitor to a WebM (VP8) or MP4 (H.264) file, plus still frames out of a recording.

Each recording has its own Mutter ScreenCast session, independent from the screenshot/input session (which
closes when idle). WebM uses the pipeline of GNOME's own screen recorder (PipeWire -> vp8enc -> webmmux, all
part of the stock desktop); MP4 uses the graphics card's H.264 encoder when there is one (NVIDIA: nvh264enc)
and OpenH264 otherwise. Frames arrive only when the screen changes (at most `fps` per second, at least one per
second), so a still screen costs almost nothing. A recording ends when asked, at its time limit, when the disk
is nearly full or when the compositor takes the stream away; in every case the file is finalised properly.

- `models`: typed recording state and metadata.
- `state`: recorder state and compatibility entry points.
- `paths`: directory, filename and collision handling.
- `encoders`: format choice and encoder/muxer pipeline fragments.
- `lifecycle`: request limits, start/stop, lookup and completion bookkeeping.
- `pipeline`: D-Bus stream launch, per-recording watcher and teardown.
- `frames`: file decoding and evenly spaced JPEG stills.

The daemon is the caller; the monitor and panel consume the paths and journal metadata. Settings are
the `record_*` keys of the [pcctl configuration](../README.md). Files default to the localized Videos/pcctl
directory and use screen-YYYYMMDD-HHMMSS-mINDEX with a numeric suffix on collision. The supplied
filename decides the container before the request and default. The metadata includes the original
path spelling, with Path used for filesystem operations. The lock covers creation and bookkeeping,
and the watcher alone reads its pipeline bus and ends the recording. The supervised machine's continuous
recording is excluded from the implicit recording selection. EOS allows the muxer to finalize the index;
MP4 reserves index space and updates it every second. The recorder stops below 300 MB free, keeps 30
finished records (returns ten in status), and allows four active records. GStreamer, GLib and Gio load
at point of use; Any represents the dynamic pipeline and D-Bus result at that boundary only.
