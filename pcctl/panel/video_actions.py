"""Video actions and selection callbacks."""

from __future__ import annotations

from typing import TYPE_CHECKING

from .widgets import GtkObject

if TYPE_CHECKING:
    from .view_types import PanelView


def seek_requested(panel: PanelView, unused_scale: GtkObject, unused_scroll: GtkObject, value: float) -> bool:
    """Seek the recording to the requested time."""
    panel.player.seek(value)
    return False


def page_changed(panel: PanelView, *unused_args: object) -> None:
    """Pause playback when leaving the recording page."""
    if panel.pages.get_visible_child_name() != "videos" and panel.player.playing:
        panel.player.toggle()  # do not keep playing a video nobody is looking at


def open_video(panel: PanelView) -> None:
    """Open the selected recording in the system video player."""
    Gio = panel.ui.gio
    GLib = panel.ui.glib
    if panel.player.path:
        if panel.player.playing:
            panel.player.toggle()
        try:
            Gio.AppInfo.launch_default_for_uri(Gio.File.new_for_path(panel.player.path).get_uri(), None)
        except GLib.Error as error:
            panel.show_notice(f"Nessun lettore video per questo file: {error.message}")


def show_video(panel: PanelView) -> None:
    """Reveal the selected recording in the file manager."""
    Gio = panel.ui.gio
    GLib = panel.ui.glib
    if not panel.player.path:
        return
    uri = Gio.File.new_for_path(panel.player.path).get_uri()
    try:
        Gio.bus_get_sync(Gio.BusType.SESSION, None).call_sync(
            "org.freedesktop.FileManager1",
            "/org/freedesktop/FileManager1",
            "org.freedesktop.FileManager1",
            "ShowItems",
            GLib.Variant("(ass)", ([uri], "")),
            None,
            Gio.DBusCallFlags.NONE,
            3000,
            None,
        )
    except GLib.Error:
        Gio.AppInfo.launch_default_for_uri(Gio.File.new_for_path(panel.player.path).get_parent().get_uri(), None)


def trash_video(panel: PanelView) -> None:
    """Confirm and trash a completed recording."""
    Adw = panel.ui.adw
    Gio = panel.ui.gio
    GLib = panel.ui.glib
    Gtk = panel.ui.gtk
    video = panel.selected_video()
    if video is None:
        return
    if video["active"]:
        panel.show_notice("La registrazione è ancora in corso: fermala prima (pcctl record stop)")
        return
    # Keep the dialog from changing layout under the pointer.
    dialog = Adw.AlertDialog(
        heading="Spostare la registrazione nel cestino?", body=video["name"], prefer_wide_layout=True
    )
    dialog.add_response("cancel", "Annulla")
    dialog.add_response("trash", "Sposta nel cestino")
    dialog.set_response_appearance("trash", Adw.ResponseAppearance.DESTRUCTIVE)
    dialog.set_default_response("cancel")
    dialog.set_close_response("cancel")

    def answered(unused_dialog: GtkObject, response: str) -> None:
        if response != "trash":
            return
        try:
            Gio.File.new_for_path(video["path"]).trash(None)
        except GLib.Error as error:
            panel.show_notice(f"Non riesco a spostare {video['name']} nel cestino: {error.message}")
            return
        panel.player.load(None)
        panel.video_selection.set_selected(Gtk.INVALID_LIST_POSITION)
        panel.wake_videos.set()

    dialog.connect("response", answered)
    dialog.present(panel)
