"""Activity list, filtering and viewport callbacks."""

from __future__ import annotations

from typing import TYPE_CHECKING

from .activity import matches
from .common import CHIPS
from .widgets import GtkObject, box, fill, label, margins, scroller

if TYPE_CHECKING:
    from .view_types import PanelView


def activity_pane(panel: PanelView) -> GtkObject:
    """Create the filter toolbar, activity list and details area."""
    Gio = panel.ui.gio
    Gtk = panel.ui.gtk
    pane = box(panel.ui, vertical=True, spacing=0)
    pane.set_hexpand(True)
    toolbar = box(panel.ui, vertical=True, spacing=6)
    margins(toolbar, 12, 7)
    pane.append(toolbar)
    heading = box(panel.ui, spacing=8)
    toolbar.append(heading)
    heading.append(label(panel.ui, "Attività", "panel-heading", expand=True))
    panel.pending_hint = label(panel.ui, "", "dim-label", "panel-compact")
    panel.pending_hint.set_visible(False)
    heading.append(panel.pending_hint)
    panel.reads = Gtk.CheckButton(label="Mostra letture")
    panel.reads.connect("toggled", panel.reads_changed)
    heading.append(panel.reads)
    chips = box(panel.ui, spacing=5)
    toolbar.append(chips)
    panel.all_chip = None
    for key, title in CHIPS.items():
        button = Gtk.ToggleButton(label=title)
        button.add_css_class("panel-chip")
        if panel.all_chip is None:
            panel.all_chip = button
            button.set_active(True)
        else:
            button.set_group(panel.all_chip)
        button.connect("toggled", panel.chip_changed, key)
        chips.append(button)
    panel.agent_hint = Gtk.Button(icon_name="edit-clear-symbolic", tooltip_text="Mostra tutti gli agenti")
    panel.agent_hint.add_css_class("flat")
    panel.agent_hint.set_visible(False)
    panel.agent_hint.connect("clicked", lambda *unused_args: panel.select_agent(None))
    chips.append(panel.agent_hint)

    panel.store = Gio.ListStore.new(panel.item_type)
    panel.predicate = Gtk.CustomFilter.new(
        lambda item: matches(item.row, panel.chip, panel.show_reads, panel.agent, panel.query)
    )
    filtered = Gtk.FilterListModel(model=panel.store, filter=panel.predicate)
    by_day = Gtk.CustomSorter.new(lambda a, b, *unused_args: (a.row.day > b.row.day) - (a.row.day < b.row.day))
    panel.model = Gtk.SortListModel(model=filtered, section_sorter=by_day)
    panel.selection = Gtk.SingleSelection(model=panel.model, autoselect=False, can_unselect=True)
    panel.selection.connect("notify::selected-item", panel.show_details)
    factory = Gtk.SignalListItemFactory()
    factory.connect("setup", panel.setup_row)
    factory.connect("bind", panel.bind_row)
    panel.view = Gtk.ListView(model=panel.selection, factory=factory)
    day_factory = Gtk.SignalListItemFactory()
    day_factory.connect(
        "setup", lambda unused_widget, header: header.set_child(label(panel.ui, "", "panel-day", "panel-compact"))
    )
    day_factory.connect("bind", lambda unused_widget, header: fill(header.get_child(), header.get_item().row.day))
    panel.view.set_header_factory(day_factory)
    scroll = scroller(panel.ui, panel.view)
    wheel = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.VERTICAL)
    wheel.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
    wheel.connect("scroll", panel.wheel)
    scroll.add_controller(wheel)
    panel.adjustment = scroll.get_vadjustment()
    panel.adjustment.connect("changed", panel.scroll_changed)
    panel.adjustment.connect("value-changed", panel.scroll_moved)
    panel.empty_activity = Gtk.Label(label="Nessuna attività da mostrare", vexpand=True)
    panel.empty_activity.add_css_class("dim-label")
    panel.activity_stack = Gtk.Stack(vexpand=True)
    panel.activity_stack.add_named(scroll, "list")
    panel.activity_stack.add_named(panel.empty_activity, "empty")
    panel.activity_stack.set_visible_child_name("empty")
    panel.model.connect("items-changed", panel.sync_activity)
    pane.append(Gtk.Separator())
    pane.append(panel.activity_stack)

    panel.details = box(panel.ui, vertical=True)
    panel.details.set_visible(False)
    panel.details.append(Gtk.Separator())
    detail_heading = box(panel.ui, spacing=6)
    margins(detail_heading, 12, 2)
    detail_heading.append(label(panel.ui, "Dettagli dell’operazione", "panel-heading", "panel-compact", expand=True))
    close = Gtk.Button(icon_name="window-close-symbolic", tooltip_text="Chiudi dettagli")
    close.add_css_class("flat")
    close.connect("clicked", lambda *unused_args: panel.selection.set_selected(Gtk.INVALID_LIST_POSITION))
    detail_heading.append(close)
    panel.details.append(detail_heading)
    panel.detail_text = Gtk.TextView(
        editable=False,
        cursor_visible=True,
        monospace=True,
        wrap_mode=Gtk.WrapMode.WORD_CHAR,
        left_margin=12,
        right_margin=12,
        top_margin=3,
        bottom_margin=6,
    )
    detail_scroll = scroller(panel.ui, panel.detail_text)
    detail_scroll.set_vexpand(False)
    detail_scroll.set_min_content_height(132)
    panel.details.append(detail_scroll)
    pane.append(panel.details)
    return pane


def setup_row(panel: PanelView, unused_factory: GtkObject, item: GtkObject) -> None:
    """Create the widgets for an activity list row."""
    Gtk = panel.ui.gtk
    line = box(panel.ui, spacing=10)
    line.add_css_class("panel-event")
    clock = label(panel.ui, "", "dim-label", "numeric", "panel-compact")
    clock.set_width_chars(8)
    clock.set_valign(Gtk.Align.START)
    who = label(panel.ui, "", "panel-who", "panel-compact")
    who.set_width_chars(14)
    who.set_max_width_chars(15)
    who.set_valign(Gtk.Align.START)
    line.append(clock)
    line.append(who)
    body = box(panel.ui, vertical=True, spacing=1)
    body.set_hexpand(True)
    description = label(panel.ui)
    focus = label(panel.ui, "", "dim-label", "panel-compact")
    error = label(panel.ui, "", "panel-error", "panel-compact")
    for widget in (description, focus, error):
        body.append(widget)
    line.append(body)
    line.fields = clock, who, description, focus, error
    item.set_child(line)


def bind_row(panel: PanelView, unused_factory: GtkObject, item: GtkObject) -> None:
    """Populate an activity row from its rendered data."""
    row = item.get_item().row
    clock, who, description, focus, error = item.get_child().fields
    who.set_css_classes(["panel-who", "panel-compact", row.kind])
    fill(clock, row.clock)
    fill(who, row.who)
    fill(description, " ".join(row.description.splitlines()))
    fill(focus, f"· {row.focus}" if row.focus else "")
    fill(error, "✗ " + " ".join(row.error.splitlines()) if row.error else "")


def show_details(panel: PanelView, selection: GtkObject, unused_property: GtkObject) -> None:
    """Show the selected operation and stop following the stream."""
    GLib = panel.ui.glib
    Gtk = panel.ui.gtk
    item = selection.get_selected_item()
    panel.details.set_visible(item is not None)
    if item is None:
        return
    # Keep the selected row in sight while opening details.
    panel.follow = False
    panel.cancel_scroll()
    position = selection.get_selected()
    GLib.idle_add(lambda: panel.view.scroll_to(position, Gtk.ListScrollFlags.NONE, None) and False)
    row = item.row
    lines = [" · ".join(filter(None, (row.day, row.clock, row.who)))]
    lines.extend(("", row.text, ""))
    for title, value in (
        ("Cartella", row.cwd),
        ("Durata", row.duration),
        ("Finestra", row.focus),
        ("Errore", row.error),
    ):
        if value:
            lines.append(f"{title}  {value}")
    panel.detail_text.get_buffer().set_text("\n".join(lines).replace("\x00", "�"))


def sync_activity(panel: PanelView, *unused_args: object) -> None:
    """Choose the activity list or empty state."""
    panel.activity_stack.set_visible_child_name("list" if panel.model.get_n_items() else "empty")
    panel.schedule_scroll()


def schedule_scroll(panel: PanelView) -> None:
    """Schedule a scroll after GTK paints the next frame."""
    Gdk = panel.ui.gdk
    clock = panel.get_frame_clock()
    if panel.follow and panel.after_paint is None and clock is not None:
        panel.after_paint = clock, clock.connect("after-paint", panel.scroll_to_end)
        clock.request_phase(Gdk.FrameClockPhase.AFTER_PAINT)


def scroll_to_end(panel: PanelView, unused_clock: GtkObject) -> None:
    """Move the viewport to the end when following."""
    if panel.follow:
        adj = panel.adjustment
        adj.set_value(adj.get_upper() - adj.get_page_size())
    panel.cancel_scroll()


def cancel_scroll(panel: PanelView) -> None:
    """Disconnect the pending after-paint callback."""
    if panel.after_paint is not None:
        clock, handler = panel.after_paint
        clock.disconnect(handler)
        panel.after_paint = None


def scroll_changed(panel: PanelView, unused_adjustment: GtkObject) -> None:
    """Schedule a scroll after viewport geometry changes."""
    panel.schedule_scroll()


def wheel(panel: PanelView, unused_controller: GtkObject, unused_dx: float, dy: float) -> bool:
    """Stop following when the user scrolls upward."""
    if dy < 0 and panel.adjustment.get_upper() > panel.adjustment.get_page_size():
        panel.follow = False
    return False


def scroll_moved(panel: PanelView, adj: GtkObject) -> None:
    """Track whether the viewport remains at the bottom."""
    if panel.after_paint is None or not panel.follow:
        panel.follow = adj.get_upper() - adj.get_page_size() - adj.get_value() <= 2


def jump_latest(panel: PanelView) -> None:
    """Resume following the latest activity."""
    panel.follow = True
    panel.schedule_scroll()


def refilter(panel: PanelView) -> None:
    """Refresh the activity and video filters."""
    Gtk = panel.ui.gtk
    panel.selection.set_selected(Gtk.INVALID_LIST_POSITION)
    panel.follow = True
    panel.predicate.changed(Gtk.FilterChange.DIFFERENT)
    panel.video_filter.changed(Gtk.FilterChange.DIFFERENT)
    panel.schedule_scroll()


def chip_changed(panel: PanelView, button: GtkObject, key: str) -> None:
    """Apply the selected activity category."""
    if button.get_active():
        panel.chip = key
        panel.refilter()


def reads_changed(panel: PanelView, button: GtkObject) -> None:
    """Apply the read-activity visibility setting."""
    panel.show_reads = button.get_active()
    panel.refilter()


def search_changed(panel: PanelView, entry: GtkObject) -> None:
    """Update the shared search filter."""
    panel.query = entry.get_text().strip().casefold()
    panel.refilter()


def search_mode_changed(panel: PanelView, bar: GtkObject, unused_property: GtkObject) -> None:
    """Clear the search when its bar closes."""
    if not bar.get_search_mode() and panel.search_entry.get_text():
        panel.search_entry.set_text("")
        panel.search_changed(panel.search_entry)


def select_agent(panel: PanelView, key: str | None) -> None:
    """Toggle the agent filter and card selection."""
    panel.agent = key if key != panel.agent else None
    for key, card in panel.cards.items():
        card.set_active(key == panel.agent)
    panel.agent_hint.set_visible(panel.agent is not None)
    panel.refilter()


def reset_filters(panel: PanelView) -> None:
    """Restore the default activity and video filters."""
    panel.all_chip.set_active(True)
    panel.reads.set_active(False)
    panel.search_entry.set_text("")
    panel.query = ""
    panel.select_agent(None)
