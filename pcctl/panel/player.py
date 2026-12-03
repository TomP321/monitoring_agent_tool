"""GStreamer playback state for the panel."""

from collections.abc import Callable
from dataclasses import dataclass
from types import ModuleType

from .widgets import GtkObject


@dataclass(init=False)
class Player:
    """Playback pipeline and presentation state."""

    gst: ModuleType
    changed: Callable[[], None]
    path: str | None
    playing: bool
    ended: bool
    error: str
    bin: GtkObject
    bus: GtkObject
    ok: bool

    def __init__(self, Gst: ModuleType, picture: GtkObject, changed: Callable[[], None]) -> None:
        self.gst = Gst
        self.changed = changed
        self.path, self.playing, self.ended, self.error = None, False, False, ""
        self.bin = Gst.ElementFactory.make("playbin", None)
        sink = Gst.ElementFactory.make("gtk4paintablesink", None)
        self.ok = self.bin is not None and sink is not None
        if not self.ok:
            return
        self.bin.set_property("video-sink", sink)
        picture.set_paintable(sink.get_property("paintable"))
        self.bus = self.bin.get_bus()
        self.bus.add_signal_watch()
        self.bus.connect("message", self.on_message)

    def load(self, path: str | None) -> None:
        """Load a recording into the playback pipeline."""
        load(self, path)

    def toggle(self) -> None:
        """Toggle playback or resume from the beginning."""
        toggle(self)

    def seek(self, seconds: float) -> None:
        """Seek the playback pipeline to the requested position."""
        seek(self, seconds)

    def times(self) -> tuple[float | None, float | None]:
        """Return the known playback position and duration."""
        return times(self)

    def on_message(self, unused_bus: GtkObject, message: GtkObject) -> None:
        """Update playback state from a GStreamer bus message."""
        on_message(self, unused_bus, message)

    def close(self) -> None:
        """Release the playback pipeline and bus watch."""
        close(self)


def load(player: Player, path: str | None) -> None:
    """Load a recording into the playback pipeline."""
    Gst = player.gst
    if not player.ok:
        return
    player.bin.set_state(Gst.State.NULL)
    player.path, player.error, player.ended, player.playing = path, "", False, bool(path)
    if path:
        player.bin.set_property("uri", Gst.filename_to_uri(path))
        player.bin.set_state(Gst.State.PLAYING)
    player.changed()


def toggle(player: Player) -> None:
    """Toggle playback or resume from the beginning."""
    Gst = player.gst
    if not player.ok or not player.path or player.error:
        return
    if player.ended:
        player.seek(0)
    player.playing = not player.playing
    player.bin.set_state(Gst.State.PLAYING if player.playing else Gst.State.PAUSED)
    player.changed()


def seek(player: Player, seconds: float) -> None:
    """Seek the playback pipeline to the requested position."""
    Gst = player.gst
    if player.ok and player.path:
        player.ended = False
        player.bin.seek_simple(
            Gst.Format.TIME, Gst.SeekFlags.FLUSH | Gst.SeekFlags.ACCURATE, max(0, int(seconds * Gst.SECOND))
        )


def times(player: Player) -> tuple[float | None, float | None]:
    """Return the known playback position and duration."""
    Gst = player.gst
    if not player.ok or not player.path:
        return None, None
    got_p, position = player.bin.query_position(Gst.Format.TIME)
    got_d, duration = player.bin.query_duration(Gst.Format.TIME)
    return (position / Gst.SECOND if got_p else None, duration / Gst.SECOND if got_d and duration > 0 else None)


def on_message(player: Player, unused_bus: GtkObject, message: GtkObject) -> None:
    """Update playback state from a GStreamer bus message."""
    Gst = player.gst
    if message.type == Gst.MessageType.EOS:
        player.playing, player.ended = False, True
        player.bin.set_state(Gst.State.PAUSED)
        player.changed()
    elif message.type == Gst.MessageType.ERROR:
        player.error, player.playing = message.parse_error()[0].message, False
        player.bin.set_state(Gst.State.NULL)
        player.changed()


def close(player: Player) -> None:
    """Release the playback pipeline and bus watch."""
    Gst = player.gst
    if player.ok:
        player.bin.set_state(Gst.State.NULL)
        player.bus.remove_signal_watch()
