"""Recording list and player widgets."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from .. import journal, videos
from .common import KINDS, Wire
from .player import Player
from .video_rows import video_key, video_matches, video_when
from .widgets import GtkObject, box, fill, label, margins, scroller

if TYPE_CHECKING:
    from .view_types import PanelView


def videos_pane(panel: PanelView) -> GtkObject:
    """Construct the recording list and embedded video viewer."""
    Gio = panel.ui.gio
    Gtk = panel.ui.gtk
    pane = Gtk.Paned(
        orientation=Gtk.Orientation.VERTICAL,
        position=400,
        hexpand=True,
        shrink_start_child=False,
        shrink_end_child=False,
        resize_end_child=False,
    )
    viewer = box(panel.ui, vertical=True)
    viewer.set_size_request(-1, 170)
    panel.picture = Gtk.Picture(content_fit=Gtk.ContentFit.CONTAIN, can_shrink=True, hexpand=True, vexpand=True)
    screen = box(panel.ui)
    screen.add_css_class("panel-screen")
    screen.append(panel.picture)
    panel.video_hint = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER, vexpand=True)
    panel.video_hint.add_css_class("dim-label")
    margins(panel.video_hint, 24, 12)
    panel.video_stack = Gtk.Stack(vexpand=True)
    panel.video_stack.add_named(panel.video_hint, "hint")
    panel.video_stack.add_named(screen, "video")
    viewer.append(panel.video_stack)
    panel.player = Player(panel.ui.gst, panel.picture, panel.player_changed)

    controls = box(panel.ui, spacing=6)
    margins(controls, 12, 5)
    panel.play = Gtk.Button(icon_name="media-playback-start-symbolic", tooltip_text="Riproduci")
    panel.play.connect("clicked", lambda *unused_args: panel.player.toggle())
    panel.seek = Gtk.Scale(orientation=Gtk.Orientation.HORIZONTAL, hexpand=True, draw_value=False)
    panel.seek.set_range(0, 1)
    panel.seek.connect("change-value", panel.seek_requested)
    panel.video_time = label(panel.ui, "", "numeric", "panel-compact")
    panel.video_time.set_width_chars(11)
    panel.video_time.set_xalign(1)
    controls.append(panel.play)
    controls.append(panel.seek)
    controls.append(panel.video_time)
    panel.video_buttons = [panel.play, panel.seek]
    for icon, tip, action in (
        ("video-x-generic-symbolic", "Apri nel lettore video", panel.open_video),
        ("folder-open-symbolic", "Mostra nella cartella", panel.show_video),
        ("user-trash-symbolic", "Sposta nel cestino", panel.trash_video),
    ):
        button = Gtk.Button(icon_name=icon, tooltip_text=tip)
        button.add_css_class("flat")
        button.connect("clicked", lambda *unused_args, run=action: run())
        controls.append(button)
        panel.video_buttons.append(button)
    viewer.append(controls)
    pane.set_start_child(viewer)

    panel.video_store = Gio.ListStore.new(panel.item_type)
    panel.video_filter = Gtk.CustomFilter.new(lambda item: video_matches(item.row, panel.agent, panel.query))
    panel.video_selection = Gtk.SingleSelection(
        model=Gtk.FilterListModel(model=panel.video_store, filter=panel.video_filter),
        autoselect=False,
        can_unselect=True,
    )
    panel.video_selection.connect("notify::selected-item", panel.video_selected)
    factory = Gtk.SignalListItemFactory()
    factory.connect("setup", panel.setup_video)
    factory.connect("bind", panel.bind_video)
    panel.video_list = Gtk.ListView(model=panel.video_selection, factory=factory)
    panel.video_empty = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER, vexpand=True)
    panel.video_empty.add_css_class("dim-label")
    margins(panel.video_empty, 24, 12)
    panel.video_list_stack = Gtk.Stack()
    panel.video_list_stack.set_size_request(-1, 150)
    panel.video_list_stack.add_named(panel.video_empty, "empty")
    panel.video_list_stack.add_named(scroller(panel.ui, panel.video_list), "list")
    panel.video_selection.connect("items-changed", lambda *unused_args: panel.sync_videos())
    pane.set_end_child(panel.video_list_stack)
    panel.player_changed()
    panel.sync_videos()
    return pane


def setup_video(panel: PanelView, unused_factory: GtkObject, item: GtkObject) -> None:
    """Create the widgets for a recording list row."""
    line = box(panel.ui, spacing=10)
    line.add_css_class("panel-event")
    when = label(panel.ui, "", "dim-label", "numeric", "panel-compact")
    when.set_width_chars(8)
    who = label(panel.ui, "", "panel-who", "panel-compact")
    who.set_width_chars(14)
    who.set_max_width_chars(15)
    body = box(panel.ui, vertical=True, spacing=1)
    body.set_hexpand(True)
    name = label(panel.ui)
    facts = label(panel.ui, "", "dim-label", "panel-compact")
    body.append(name)
    body.append(facts)
    live = label(panel.ui, "● in registrazione", "panel-recording", "panel-compact")
    for widget in (when, who, body, live):
        line.append(widget)
    line.fields = when, who, name, facts, live
    item.set_child(line)


def bind_video(panel: PanelView, unused_factory: GtkObject, item: GtkObject) -> None:
    """Populate a recording row with metadata."""
    video = item.get_item().row
    when, who, name, facts, live = item.get_child().fields
    kind = video["agent"] if video["agent"] in KINDS or video["agent"] == "manual" else "other"
    who.set_css_classes(["panel-who", "panel-compact", kind])
    fill(when, video_when(video))
    fill(who, video["who"] or "—")
    who.set_visible(True)
    fill(name, video["name"])
    fill(facts, " · ".join(filter(None, videos.facts(video))))
    live.set_visible(bool(video["active"]))


def sync_videos(panel: PanelView) -> None:
    """Select the recording list or its empty-state message."""
    empty = not panel.video_selection.get_n_items()
    panel.video_list_stack.set_visible_child_name("empty" if empty else "list")
    if not empty:
        return
    if panel.videos:
        fill(panel.video_empty, "Nessuna registrazione corrisponde ai filtri")
    else:
        where = journal.short_path(panel.video_dir) if panel.video_dir else ""
        fill(
            panel.video_empty,
            "Nessuna registrazione"
            + (f" in {where}" if where else "")
            + "\nGli agenti le creano con lo strumento record; tu con: pcctl record start",
        )


def receive_videos(panel: PanelView, found: list[Wire], directory: str) -> None:
    """Refresh the recording inventory and retain selection."""
    panel.videos, panel.video_dir = found, directory
    keys = [video_key(v) for v in found]
    if keys != panel.video_keys:
        panel.video_keys = keys
        playing = panel.player.path
        panel.video_store.splice(0, panel.video_store.get_n_items(), [panel.item_type(v) for v in found])
        if playing:  # the list was rebuilt: put the selection back where it was
            model = panel.video_selection
            at = next((i for i in range(model.get_n_items()) if model.get_item(i).row["path"] == playing), None)
            if at is not None:
                model.set_selected(at)
            elif not any(v["path"] == playing for v in found):
                panel.player.load(None)  # the file is gone
    panel.sync_videos()


def video_selected(panel: PanelView, selection: GtkObject, unused_property: GtkObject) -> None:
    """Load the selected recording into the player."""
    item = selection.get_selected_item()
    path = item.row["path"] if item is not None else None
    if path and path != panel.player.path:
        panel.player.load(path)


def selected_video(panel: PanelView) -> Wire | None:
    """Find the recording represented by the player."""
    return next((v for v in panel.videos if v["path"] == panel.player.path), None)


def player_changed(panel: PanelView) -> None:
    """Refresh the player controls and status message."""
    player, video = panel.player, None
    video = panel.selected_video() if player.path else None
    if not player.ok:
        fill(
            panel.video_hint,
            "Il lettore integrato non è disponibile qui (manca gtk4paintablesink): "
            "apri le registrazioni con il lettore video.",
        )
    elif player.error:
        fill(panel.video_hint, f"Non riesco a riprodurre {video['name'] if video else 'il file'}:\n{player.error}")
    else:
        fill(panel.video_hint, "Seleziona una registrazione per guardarla")
    panel.video_stack.set_visible_child_name("video" if player.path and player.ok and not player.error else "hint")
    panel.play.set_icon_name("media-playback-pause-symbolic" if player.playing else "media-playback-start-symbolic")
    panel.play.set_tooltip_text("Pausa" if player.playing else "Riproduci")
    for widget in panel.video_buttons:
        widget.set_sensitive(bool(player.path))
    panel.update_player()


def update_player(panel: PanelView) -> bool:
    """Refresh the playback seek controls and elapsed time."""
    GLib = panel.ui.glib
    position, duration = panel.player.times()
    if duration:
        panel.seek.set_range(0, duration)
        if position is not None:
            panel.seek.set_value(min(position, duration))
    elif not panel.player.path:
        panel.seek.set_range(0, 1)
        panel.seek.set_value(0)
    fill(panel.video_time, f"{videos.clock(position or 0)} / {videos.clock(duration)}" if duration else "")
    return cast(bool, GLib.SOURCE_CONTINUE)
