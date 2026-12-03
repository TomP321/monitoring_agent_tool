"""Create the panel GTK application and callbacks."""

from collections.abc import Callable
from typing import cast

from ..configuration import Configuration
from . import activity_updates, activity_view, agent_view, video_actions, video_view, window
from .activity import Activity
from .cards import card_class
from .common import Wire
from .style import CSS
from .view_types import PanelView
from .widgets import GtkModules, GtkObject


def application(ui: GtkModules, settings: Configuration, *, demo: bool) -> GtkObject:
    """Create a normal or demonstration application."""
    Adw, Gdk, Gio, GObject, Gtk = ui.adw, ui.gdk, ui.gio, ui.gobject, ui.gtk

    class Item(GObject.Object):  # type: ignore[misc, name-defined]
        """GTK list item carrying a rendered row."""

        def __init__(self, row: Activity | Wire) -> None:
            super().__init__()
            self.row = row

    AgentCard = card_class(ui)

    class Panel(Adw.ApplicationWindow):  # type: ignore[misc, name-defined]
        """Concrete GTK window, delegating view operations."""

        def __init__(self, app: GtkObject) -> None:
            super().__init__(application=app, title="Agenti", default_width=1180, default_height=760)
            self.ui = ui
            self.item_type = Item
            self.card_type = AgentCard
            self.settings = settings
            self.demo = demo
            window.initialize(cast(PanelView, self))

        def add_window_action(self, name: str, callback: Callable[[], object]) -> None:
            """Register a callback as an application-window action."""
            window.add_window_action(cast(PanelView, self), name, callback)

        def build_header(self) -> GtkObject:
            """Create the header, menu and search bar."""
            return window.build_header(cast(PanelView, self))

        def agents_pane(self) -> GtkObject:
            """Create the agent-card pane."""
            return window.agents_pane(cast(PanelView, self))

        def close_panel(self, *unused_args: object) -> bool:
            """Stop the workers, player and timers when the window closes."""
            return window.close_panel(cast(PanelView, self), *unused_args)

        def deliver(self, callback: Callable[..., object]) -> Callable[..., None]:
            """Schedule worker results for delivery on the GTK main loop."""
            return window.deliver(cast(PanelView, self), callback)

        def start_worker(self, worker: Callable[..., None], *callbacks: Callable[..., object]) -> None:
            """Start one background worker with main-loop callbacks."""
            window.start_worker(cast(PanelView, self), worker, *callbacks)

        def activity_pane(self) -> GtkObject:
            """Create the filter toolbar, activity list and details area."""
            return activity_view.activity_pane(cast(PanelView, self))

        def setup_row(self, unused_factory: GtkObject, item: GtkObject) -> None:
            """Create the widgets for an activity list row."""
            activity_view.setup_row(cast(PanelView, self), unused_factory, item)

        def bind_row(self, unused_factory: GtkObject, item: GtkObject) -> None:
            """Populate an activity row from its rendered data."""
            activity_view.bind_row(cast(PanelView, self), unused_factory, item)

        def show_details(self, selection: GtkObject, unused_property: GtkObject) -> None:
            """Show the selected operation and stop following the stream."""
            activity_view.show_details(cast(PanelView, self), selection, unused_property)

        def sync_activity(self, *unused_args: object) -> None:
            """Choose the activity list or empty state."""
            activity_view.sync_activity(cast(PanelView, self), *unused_args)

        def schedule_scroll(self) -> None:
            """Schedule a scroll after GTK paints the next frame."""
            activity_view.schedule_scroll(cast(PanelView, self))

        def scroll_to_end(self, unused_clock: GtkObject) -> None:
            """Move the viewport to the end when following."""
            activity_view.scroll_to_end(cast(PanelView, self), unused_clock)

        def cancel_scroll(self) -> None:
            """Disconnect the pending after-paint callback."""
            activity_view.cancel_scroll(cast(PanelView, self))

        def scroll_changed(self, unused_adjustment: GtkObject) -> None:
            """Schedule a scroll after viewport geometry changes."""
            activity_view.scroll_changed(cast(PanelView, self), unused_adjustment)

        def wheel(self, unused_controller: GtkObject, unused_dx: float, dy: float) -> bool:
            """Stop following when the user scrolls upward."""
            return activity_view.wheel(cast(PanelView, self), unused_controller, unused_dx, dy)

        def scroll_moved(self, adj: GtkObject) -> None:
            """Track whether the viewport remains at the bottom."""
            activity_view.scroll_moved(cast(PanelView, self), adj)

        def jump_latest(self) -> None:
            """Resume following the latest activity."""
            activity_view.jump_latest(cast(PanelView, self))

        def refilter(self) -> None:
            """Refresh the activity and video filters."""
            activity_view.refilter(cast(PanelView, self))

        def chip_changed(self, button: GtkObject, key: str) -> None:
            """Apply the selected activity category."""
            activity_view.chip_changed(cast(PanelView, self), button, key)

        def reads_changed(self, button: GtkObject) -> None:
            """Apply the read-activity visibility setting."""
            activity_view.reads_changed(cast(PanelView, self), button)

        def search_changed(self, entry: GtkObject) -> None:
            """Update the shared search filter."""
            activity_view.search_changed(cast(PanelView, self), entry)

        def search_mode_changed(self, bar: GtkObject, unused_property: GtkObject) -> None:
            """Clear the search when its bar closes."""
            activity_view.search_mode_changed(cast(PanelView, self), bar, unused_property)

        def select_agent(self, key: str | None) -> None:
            """Toggle the agent filter and card selection."""
            activity_view.select_agent(cast(PanelView, self), key)

        def reset_filters(self) -> None:
            """Restore the default activity and video filters."""
            activity_view.reset_filters(cast(PanelView, self))

        def apply_rows(self, removed: int, rows: list[Activity]) -> None:
            """Apply the buffer trim and append operations to the list."""
            activity_updates.apply_rows(cast(PanelView, self), removed, rows)

        def toggle_pause(self, button: GtkObject) -> None:
            """Pause or resume the activity stream."""
            activity_updates.toggle_pause(cast(PanelView, self), button)

        def update_pending(self) -> None:
            """Refresh the paused-row count."""
            activity_updates.update_pending(cast(PanelView, self))

        def receive_journal(self, rows: list[Activity], count: int | None) -> None:
            """Apply an activity batch and refresh the daily count."""
            activity_updates.receive_journal(cast(PanelView, self), rows, count)

        def videos_pane(self) -> GtkObject:
            """Construct the recording list and embedded video viewer."""
            return video_view.videos_pane(cast(PanelView, self))

        def setup_video(self, unused_factory: GtkObject, item: GtkObject) -> None:
            """Create the widgets for a recording list row."""
            video_view.setup_video(cast(PanelView, self), unused_factory, item)

        def bind_video(self, unused_factory: GtkObject, item: GtkObject) -> None:
            """Populate a recording row with metadata."""
            video_view.bind_video(cast(PanelView, self), unused_factory, item)

        def sync_videos(self) -> None:
            """Select the recording list or its empty-state message."""
            video_view.sync_videos(cast(PanelView, self))

        def receive_videos(self, found: list[Wire], directory: str) -> None:
            """Refresh the recording inventory and retain selection."""
            video_view.receive_videos(cast(PanelView, self), found, directory)

        def video_selected(self, selection: GtkObject, unused_property: GtkObject) -> None:
            """Load the selected recording into the player."""
            video_view.video_selected(cast(PanelView, self), selection, unused_property)

        def selected_video(self) -> Wire | None:
            """Find the recording represented by the player."""
            return video_view.selected_video(cast(PanelView, self))

        def player_changed(self) -> None:
            """Refresh the player controls and status message."""
            video_view.player_changed(cast(PanelView, self))

        def update_player(self) -> bool:
            """Refresh the playback seek controls and elapsed time."""
            return video_view.update_player(cast(PanelView, self))

        def seek_requested(self, unused_scale: GtkObject, unused_scroll: GtkObject, value: float) -> bool:
            """Seek the recording to the requested time."""
            return video_actions.seek_requested(cast(PanelView, self), unused_scale, unused_scroll, value)

        def page_changed(self, *unused_args: object) -> None:
            """Pause playback when leaving the recording page."""
            video_actions.page_changed(cast(PanelView, self), *unused_args)

        def open_video(self) -> None:
            """Open the selected recording in the system video player."""
            video_actions.open_video(cast(PanelView, self))

        def show_video(self) -> None:
            """Reveal the selected recording in the file manager."""
            video_actions.show_video(cast(PanelView, self))

        def trash_video(self) -> None:
            """Confirm and trash a completed recording."""
            video_actions.trash_video(cast(PanelView, self))

        def notify_changed(self, action: GtkObject, value: GtkObject) -> None:
            """Update the notification preference."""
            agent_view.notify_changed(cast(PanelView, self), action, value)

        def tell(self, agents: list[Wire], now: float) -> None:
            """Send or withdraw agent transition notifications."""
            agent_view.tell(cast(PanelView, self), agents, now)

        def receive_daemon(self, agents: list[Wire], now: float | None, snapshot: Wire, status: str) -> None:
            """Apply the latest agents and hardware snapshot."""
            agent_view.receive_daemon(cast(PanelView, self), agents, now, snapshot, status)

        def update_timers(self) -> bool:
            """Refresh agent durations using the received time reference."""
            return agent_view.update_timers(cast(PanelView, self))

        def update_hardware(self, snapshot: Wire) -> None:
            """Update the hardware meter widgets."""
            agent_view.update_hardware(cast(PanelView, self), snapshot)

        def update_status(self) -> None:
            """Render agent counts, journal count and connection status."""
            agent_view.update_status(cast(PanelView, self))

        def show_notice(self, text: str, seconds: float = 8) -> None:
            """Show a temporary status-line message."""
            agent_view.show_notice(cast(PanelView, self), text, seconds)

    def activate(app: GtkObject) -> None:
        window = app.get_active_window()
        if window is None:
            css = Gtk.CssProvider()
            css.load_from_string(CSS)
            # Keep the panel's spacing and contrast with desktop themes that style generic widgets.
            Gtk.StyleContext.add_provider_for_display(
                Gdk.Display.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_USER + 1
            )
            window = Panel(app)
        window.present()

    # The demonstration is an application of its own: it can run next to the real panel.
    app = Adw.Application(application_id="local.pcctl.Panel" + (".Demo" if demo else ""))
    app.connect("activate", activate)
    present = Gio.SimpleAction.new("present", None)
    present.connect("activate", lambda *unused_args: app.activate())
    app.add_action(present)
    return app
