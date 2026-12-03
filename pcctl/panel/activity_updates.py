"""Activity queue and pause updates."""

from __future__ import annotations

from typing import TYPE_CHECKING

from .activity import Activity
from .widgets import GtkObject, fill

if TYPE_CHECKING:
    from .view_types import PanelView


def apply_rows(panel: PanelView, removed: int, rows: list[Activity]) -> None:
    """Apply the buffer trim and append operations to the list."""
    if not removed and not rows:
        return
    # Keep following while GTK adjusts the viewport anchor during a head trim.
    panel.schedule_scroll()
    if removed == panel.store.get_n_items():
        panel.store.splice(0, removed, [panel.item_type(row) for row in rows])
    else:
        if removed:
            panel.store.splice(0, removed, [])
        if rows:
            panel.store.splice(panel.store.get_n_items(), 0, [panel.item_type(row) for row in rows])


def toggle_pause(panel: PanelView, button: GtkObject) -> None:
    """Pause or resume the activity stream."""
    paused = button.get_active()
    button.set_icon_name("media-playback-start-symbolic" if paused else "media-playback-pause-symbolic")
    button.set_tooltip_text("Riprendi l’attività" if paused else "Metti in pausa")
    panel.apply_rows(*panel.buffer.set_paused(paused))
    panel.update_pending()


def update_pending(panel: PanelView) -> None:
    """Refresh the paused-row count."""
    if panel.buffer.paused:
        count = panel.buffer.pending_count
        pending = f"{count} {'nuova' if count == 1 else 'nuove'}" if count else "In pausa"
        fill(panel.pending_hint, pending)
    else:
        fill(panel.pending_hint, "")


def receive_journal(panel: PanelView, rows: list[Activity], count: int | None) -> None:
    """Apply an activity batch and refresh the daily count."""
    if rows:
        panel.apply_rows(*panel.buffer.push(rows))
        panel.update_pending()
    if panel.journal_count != count:
        panel.journal_count = count
        panel.update_status()
