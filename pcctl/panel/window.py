"""Window setup and worker lifecycle."""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import TYPE_CHECKING, cast

from .. import journal
from .activity import ActivityBuffer
from .demo import demo_worker
from .widgets import GtkObject, box, label, margins, scroller
from .workers import daemon_worker, journal_worker, videos_worker

if TYPE_CHECKING:
    from .view_types import PanelView


def initialize(panel: PanelView) -> None:
    """Build the window and start its background workers."""
    Adw = panel.ui.adw
    GLib = panel.ui.glib
    Gtk = panel.ui.gtk
    panel.add_css_class("panel-window")
    panel.set_size_request(760, 480)
    panel.stop = threading.Event()
    panel.buffer = ActivityBuffer()
    panel.agent = None
    panel.chip = "all"
    panel.query = ""
    panel.show_reads = False
    panel.follow = True
    panel.after_paint = None
    panel.agents = []
    panel.cards = {}
    panel.card_order = []
    panel.agent_time = None
    panel.journal_count = 0
    panel.status = "connessione al demone…"
    panel.known_states = None
    panel.notify = True
    panel.videos, panel.video_dir, panel.video_keys = [], "", None
    panel.notice, panel.notice_until = "", 0.0  # a message that stays in the status line a while
    panel.wake_videos = threading.Event()

    layout = Adw.ToolbarView()
    panel.set_content(layout)
    layout.add_top_bar(panel.build_header())
    main = box(panel.ui, vertical=True)
    layout.set_content(main)
    main.append(panel.search_bar)
    panel.hardware = Gtk.FlowBox(homogeneous=True, max_children_per_line=6, selection_mode=Gtk.SelectionMode.NONE)
    panel.hardware.add_css_class("panel-strip")
    panel.hardware_widgets = {}
    panel.hardware.set_visible(False)
    main.append(panel.hardware)
    main.append(Gtk.Separator())

    body = Gtk.Paned(
        orientation=Gtk.Orientation.HORIZONTAL,
        position=332,
        vexpand=True,
        resize_start_child=False,
        shrink_start_child=False,
        shrink_end_child=False,
    )
    main.append(body)
    body.set_start_child(panel.agents_pane())
    panel.pages = Adw.ViewStack()
    panel.pages.add_titled_with_icon(panel.activity_pane(), "activity", "Attività", "view-list-symbolic")
    panel.pages.add_titled_with_icon(panel.videos_pane(), "videos", "Registrazioni", "camera-video-symbolic")
    panel.pages.connect("notify::visible-child-name", panel.page_changed)
    body.set_end_child(panel.pages)
    panel.header.set_title_widget(Adw.ViewSwitcher(stack=panel.pages, policy=Adw.ViewSwitcherPolicy.WIDE))
    panel.status_line = label(panel.ui, "", "dim-label", "panel-compact")
    panel.status_line.set_tooltip_text(journal.FILE)
    margins(panel.status_line, 16, 7)
    main.append(Gtk.Separator())
    main.append(panel.status_line)
    panel.update_status()
    panel.connect("map", lambda *unused_args: panel.schedule_scroll())
    panel.connect("close-request", panel.close_panel)
    panel.tick = GLib.timeout_add_seconds(1, panel.update_timers)
    panel.video_tick = GLib.timeout_add(250, panel.update_player)
    threading.Thread(
        target=videos_worker,
        name="_videos_worker",
        daemon=True,
        args=(panel.stop, panel.deliver(panel.receive_videos), panel.wake_videos, panel.settings),
    ).start()
    if panel.demo:
        panel.start_worker(demo_worker, panel.receive_daemon, panel.receive_journal)
    else:
        panel.start_worker(journal_worker, panel.receive_journal)
        panel.start_worker(daemon_worker, panel.receive_daemon)


def add_window_action(panel: PanelView, name: str, callback: Callable[[], object]) -> None:
    """Register a callback as an application-window action."""
    Gio = panel.ui.gio
    action = Gio.SimpleAction.new(name, None)
    action.connect("activate", lambda *unused_args: callback())
    panel.add_action(action)


def build_header(panel: PanelView) -> GtkObject:
    """Create the header, menu and search bar."""
    Adw = panel.ui.adw
    Gio = panel.ui.gio
    GLib = panel.ui.glib
    GObject = panel.ui.gobject
    Gtk = panel.ui.gtk
    header = panel.header = Adw.HeaderBar()
    search = Gtk.ToggleButton(icon_name="system-search-symbolic", tooltip_text="Cerca nell’attività")
    panel.pause = Gtk.ToggleButton(icon_name="media-playback-pause-symbolic", tooltip_text="Metti in pausa")
    panel.pause.connect("toggled", panel.toggle_pause)
    menu = Gio.Menu()
    panel.add_window_action("latest", panel.jump_latest)
    panel.add_window_action("reset", panel.reset_filters)
    panel.add_window_action("close", panel.close)
    notify = Gio.SimpleAction.new_stateful("notify", None, GLib.Variant.new_boolean(True))  # noqa: FBT003 - GLib API
    notify.connect("change-state", panel.notify_changed)
    panel.add_action(notify)
    menu.append("Avvisami quando un agente aspetta o ha finito", "win.notify")
    menu.append("Vai all’ultima attività", "win.latest")
    menu.append("Azzera filtri", "win.reset")
    menu.append("Chiudi", "win.close")
    header.pack_end(Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu, tooltip_text="Menu"))
    header.pack_end(panel.pause)
    header.pack_end(search)

    panel.search_entry = Gtk.SearchEntry(placeholder_text="Cerca agente, operazione, finestra o errore")
    panel.search_entry.set_size_request(360, -1)
    panel.search_entry.set_hexpand(True)
    panel.search_entry.connect("search-changed", panel.search_changed)
    panel.search_bar = Gtk.SearchBar(child=panel.search_entry)
    panel.search_bar.connect_entry(panel.search_entry)
    panel.search_bar.bind_property("search-mode-enabled", search, "active", GObject.BindingFlags.BIDIRECTIONAL)
    panel.search_bar.connect("notify::search-mode-enabled", panel.search_mode_changed)
    panel.add_window_action("search", lambda: search.set_active(not search.get_active()))
    panel.get_application().set_accels_for_action("win.search", ["<Primary>f"])
    panel.get_application().set_accels_for_action("win.close", ["<Primary>w"])
    return header


def agents_pane(panel: PanelView) -> GtkObject:
    """Create the agent-card pane."""
    pane = box(panel.ui, vertical=True, spacing=8)
    pane.set_size_request(286, -1)
    heading = label(panel.ui, "Agenti", "panel-heading", expand=True)
    margins(heading, 16, 9)
    pane.append(heading)

    panel.agent_cards = box(panel.ui, vertical=True, spacing=8)
    margins(panel.agent_cards, 12, 2)
    panel.empty_agents = label(panel.ui, "Nessun agente in esecuzione", "dim-label")
    margins(panel.empty_agents, 4, 5)
    panel.agent_cards.append(panel.empty_agents)
    pane.append(scroller(panel.ui, panel.agent_cards))
    return pane


def close_panel(panel: PanelView, *unused_args: object) -> bool:
    """Stop the workers, player and timers when the window closes."""
    GLib = panel.ui.glib
    panel.stop.set()
    panel.wake_videos.set()
    panel.player.close()
    GLib.source_remove(panel.tick)
    GLib.source_remove(panel.video_tick)
    panel.cancel_scroll()
    return False


def deliver(panel: PanelView, callback: Callable[..., object]) -> Callable[..., None]:
    """Schedule worker results for delivery on the GTK main loop."""
    GLib = panel.ui.glib

    def emit(*args: object) -> None:
        def update() -> bool:
            if not panel.stop.is_set():
                callback(*args)
            return cast(bool, GLib.SOURCE_REMOVE)

        GLib.idle_add(update)

    return emit


def start_worker(panel: PanelView, worker: Callable[..., None], *callbacks: Callable[..., object]) -> None:
    """Start one background worker with main-loop callbacks."""
    thread = threading.Thread(
        target=worker, args=(panel.stop, *map(panel.deliver, callbacks)), name="_" + worker.__name__, daemon=True
    )
    thread.start()
