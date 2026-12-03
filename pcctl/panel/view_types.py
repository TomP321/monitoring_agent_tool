"""Typed boundary between GTK widgets and panel view functions."""

import threading
from collections.abc import Callable
from typing import Protocol

from ..configuration import Configuration
from .activity import Activity, ActivityBuffer
from .common import Wire
from .player import Player
from .widgets import GtkModules, GtkObject


class PanelView(Protocol):
    """State and callbacks of the concrete GTK window."""

    ui: GtkModules
    item_type: GtkObject
    card_type: GtkObject
    settings: Configuration
    demo: bool
    activity_stack: GtkObject
    adjustment: GtkObject
    after_paint: tuple[GtkObject, int] | None
    agent: str | None
    agent_cards: GtkObject
    agent_hint: GtkObject
    agent_time: tuple[float, float] | None
    agents: list[Wire]
    all_chip: GtkObject
    buffer: ActivityBuffer
    card_order: list[str]
    cards: dict[str, GtkObject]
    chip: str
    detail_text: GtkObject
    details: GtkObject
    empty_activity: GtkObject
    empty_agents: GtkObject
    follow: bool
    hardware: GtkObject
    hardware_widgets: dict[str, tuple[GtkObject, GtkObject, GtkObject]]
    header: GtkObject
    journal_count: int | None
    known_states: dict[str | None, tuple[str, float | None]] | None
    model: GtkObject
    notice: str
    notice_until: float
    notify: bool
    pages: GtkObject
    pause: GtkObject
    pending_hint: GtkObject
    picture: GtkObject
    play: GtkObject
    player: Player
    predicate: GtkObject
    query: str
    reads: GtkObject
    search_bar: GtkObject
    search_entry: GtkObject
    seek: GtkObject
    selection: GtkObject
    show_reads: bool
    status: str
    status_line: GtkObject
    stop: threading.Event
    store: GtkObject
    tick: int
    video_buttons: list[GtkObject]
    video_dir: str
    video_empty: GtkObject
    video_filter: GtkObject
    video_hint: GtkObject
    video_keys: list[tuple[object, ...]] | None
    video_list: GtkObject
    video_list_stack: GtkObject
    video_selection: GtkObject
    video_stack: GtkObject
    video_store: GtkObject
    video_tick: int
    video_time: GtkObject
    videos: list[Wire]
    view: GtkObject
    wake_videos: threading.Event

    def add_window_action(self, name: str, callback: Callable[[], object]) -> None:
        """Register a callback as an application-window action."""
        ...

    def build_header(self) -> GtkObject:
        """Create the header, menu and search bar."""
        ...

    def agents_pane(self) -> GtkObject:
        """Create the agent-card pane."""
        ...

    def activity_pane(self) -> GtkObject:
        """Create the filter toolbar, activity list and details area."""
        ...

    def videos_pane(self) -> GtkObject:
        """Construct the recording list and embedded video viewer."""
        ...

    def setup_video(self, unused_factory: GtkObject, item: GtkObject) -> None:
        """Create the widgets for a recording list row."""
        ...

    def bind_video(self, unused_factory: GtkObject, item: GtkObject) -> None:
        """Populate a recording row with metadata."""
        ...

    def sync_videos(self) -> None:
        """Select the recording list or its empty-state message."""
        ...

    def receive_videos(self, found: list[Wire], directory: str) -> None:
        """Refresh the recording inventory and retain selection."""
        ...

    def video_selected(self, selection: GtkObject, unused_property: GtkObject) -> None:
        """Load the selected recording into the player."""
        ...

    def selected_video(self) -> Wire | None:
        """Find the recording represented by the player."""
        ...

    def player_changed(self) -> None:
        """Refresh the player controls and status message."""
        ...

    def update_player(self) -> bool:
        """Refresh the playback seek controls and elapsed time."""
        ...

    def seek_requested(self, unused_scale: GtkObject, unused_scroll: GtkObject, value: float) -> bool:
        """Seek the recording to the requested time."""
        ...

    def page_changed(self, *unused_args: object) -> None:
        """Pause playback when leaving the recording page."""
        ...

    def open_video(self) -> None:
        """Open the selected recording in the system video player."""
        ...

    def show_video(self) -> None:
        """Reveal the selected recording in the file manager."""
        ...

    def trash_video(self) -> None:
        """Confirm and trash a completed recording."""
        ...

    def setup_row(self, unused_factory: GtkObject, item: GtkObject) -> None:
        """Create the widgets for an activity list row."""
        ...

    def bind_row(self, unused_factory: GtkObject, item: GtkObject) -> None:
        """Populate an activity row from its rendered data."""
        ...

    def show_details(self, selection: GtkObject, unused_property: GtkObject) -> None:
        """Show the selected operation and stop following the stream."""
        ...

    def sync_activity(self, *unused_args: object) -> None:
        """Choose the activity list or empty state."""
        ...

    def schedule_scroll(self) -> None:
        """Schedule a scroll after GTK paints the next frame."""
        ...

    def scroll_to_end(self, unused_clock: GtkObject) -> None:
        """Move the viewport to the end when following."""
        ...

    def cancel_scroll(self) -> None:
        """Disconnect the pending after-paint callback."""
        ...

    def scroll_changed(self, unused_adjustment: GtkObject) -> None:
        """Schedule a scroll after viewport geometry changes."""
        ...

    def wheel(self, unused_controller: GtkObject, unused_dx: float, dy: float) -> bool:
        """Stop following when the user scrolls upward."""
        ...

    def scroll_moved(self, adj: GtkObject) -> None:
        """Track whether the viewport remains at the bottom."""
        ...

    def jump_latest(self) -> None:
        """Resume following the latest activity."""
        ...

    def refilter(self) -> None:
        """Refresh the activity and video filters."""
        ...

    def chip_changed(self, button: GtkObject, key: str) -> None:
        """Apply the selected activity category."""
        ...

    def reads_changed(self, button: GtkObject) -> None:
        """Apply the read-activity visibility setting."""
        ...

    def search_changed(self, entry: GtkObject) -> None:
        """Update the shared search filter."""
        ...

    def search_mode_changed(self, bar: GtkObject, unused_property: GtkObject) -> None:
        """Clear the search when its bar closes."""
        ...

    def select_agent(self, key: str | None) -> None:
        """Toggle the agent filter and card selection."""
        ...

    def reset_filters(self) -> None:
        """Restore the default activity and video filters."""
        ...

    def apply_rows(self, removed: int, rows: list[Activity]) -> None:
        """Apply the buffer trim and append operations to the list."""
        ...

    def toggle_pause(self, button: GtkObject) -> None:
        """Pause or resume the activity stream."""
        ...

    def update_pending(self) -> None:
        """Refresh the paused-row count."""
        ...

    def receive_journal(self, rows: list[Activity], count: int | None) -> None:
        """Apply an activity batch and refresh the daily count."""
        ...

    def notify_changed(self, action: GtkObject, value: GtkObject) -> None:
        """Update the notification preference."""
        ...

    def tell(self, agents: list[Wire], now: float) -> None:
        """Send or withdraw agent transition notifications."""
        ...

    def receive_daemon(self, agents: list[Wire], now: float | None, snapshot: Wire, status: str) -> None:
        """Apply the latest agents and hardware snapshot."""
        ...

    def update_timers(self) -> bool:
        """Refresh agent durations using the received time reference."""
        ...

    def update_hardware(self, snapshot: Wire) -> None:
        """Update the hardware meter widgets."""
        ...

    def update_status(self) -> None:
        """Render agent counts, journal count and connection status."""
        ...

    def show_notice(self, text: str, seconds: float = 8) -> None:
        """Show a temporary status-line message."""
        ...

    def deliver(self, callback: Callable[..., object]) -> Callable[..., None]:
        """Schedule worker results for delivery on the GTK main loop."""
        ...

    def start_worker(self, worker: Callable[..., None], *callbacks: Callable[..., object]) -> None:
        """Start one background worker with main-loop callbacks."""
        ...

    def close_panel(self, *unused_args: object) -> bool:
        """Stop the workers, player and timers when the window closes."""
        ...

    def add_css_class(self, *args: object, **kwargs: object) -> GtkObject:
        """GTK window boundary."""
        ...

    def set_size_request(self, *args: object, **kwargs: object) -> GtkObject:
        """GTK window boundary."""
        ...

    def set_content(self, *args: object, **kwargs: object) -> GtkObject:
        """GTK window boundary."""
        ...

    def get_application(self, *args: object, **kwargs: object) -> GtkObject:
        """GTK window boundary."""
        ...

    def connect(self, *args: object, **kwargs: object) -> GtkObject:
        """GTK window boundary."""
        ...

    def add_action(self, *args: object, **kwargs: object) -> GtkObject:
        """GTK window boundary."""
        ...

    def get_frame_clock(self, *args: object, **kwargs: object) -> GtkObject:
        """GTK window boundary."""
        ...

    def is_active(self, *args: object, **kwargs: object) -> GtkObject:
        """GTK window boundary."""
        ...

    def close(self, *args: object, **kwargs: object) -> GtkObject:
        """GTK window boundary."""
        ...
