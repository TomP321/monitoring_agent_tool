"""Agent cards, notifications, hardware and status rendering."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, cast

from .. import journal
from .agents import agent_state, agent_title, ordered_agents, transitions
from .common import KINDS, Wire
from .hardware import hardware_meters
from .widgets import GtkObject, box, fill, label

if TYPE_CHECKING:
    from .view_types import PanelView


def notify_changed(panel: PanelView, action: GtkObject, value: GtkObject) -> None:
    """Update the notification preference."""
    action.set_state(value)
    panel.notify = value.get_boolean()


def tell(panel: PanelView, agents: list[Wire], now: float) -> None:
    """Send or withdraw agent transition notifications."""
    Gio = panel.ui.gio
    if panel.known_states is None:
        panel.known_states = {}
        transitions(panel.known_states, agents, now)  # what is already so is not news
        return
    app = panel.get_application()
    for what, agent in transitions(panel.known_states, agents, now):
        tag = f"{what if what != 'resumed' else 'waiting'}-{agent['key']}"
        if what == "resumed":
            app.withdraw_notification(tag)
            continue
        if not panel.notify or (what == "finished" and panel.is_active()):
            continue
        where = journal.short_path(agent.get("cwd"))
        if what == "waiting":
            note = Gio.Notification.new(f"{agent_title(agent)} aspetta te")
            body = " ".join(str(agent.get("waiting") or "").split())
            note.set_priority(Gio.NotificationPriority.HIGH)
        else:
            note = Gio.Notification.new(f"{agent_title(agent)} ha finito")
            body = " ".join(str(agent.get("prompt") or "").split())
            body = f"«{body[:140]}»" if body else ""
        note.set_body(" · ".join(filter(None, (body, where))))
        note.set_default_action("app.present")
        app.send_notification(tag, note)


def receive_daemon(panel: PanelView, agents: list[Wire], now: float | None, snapshot: Wire, status: str) -> None:
    """Apply the latest agents and hardware snapshot."""
    panel.status = status
    panel.agents = ordered_agents(agents)
    if now is not None:
        panel.tell(panel.agents, now)
    panel.agent_time = (now, time.monotonic()) if now is not None else None
    keys = [agent["key"] for agent in panel.agents]
    if keys != panel.card_order:
        for key in panel.cards.keys() - set(keys):
            panel.agent_cards.remove(panel.cards.pop(key))
        previous = None
        for agent in panel.agents:
            key = agent["key"]
            if key not in panel.cards:
                card = panel.card_type(agent["kind"] if agent["kind"] in KINDS else "other")
                card.connect("clicked", lambda unused_widget, selected=key: panel.select_agent(selected))
                panel.cards[key] = card
                panel.agent_cards.append(card)
            card = panel.cards[key]
            panel.agent_cards.reorder_child_after(card, previous)
            previous = card
        panel.card_order = keys
        if panel.agent is not None and panel.agent not in panel.cards:
            panel.select_agent(None)
    panel.empty_agents.set_visible(not keys)
    panel.update_timers()
    panel.update_hardware(snapshot)
    panel.update_status()


def update_timers(panel: PanelView) -> bool:
    """Refresh agent durations using the received time reference."""
    GLib = panel.ui.glib
    now = None
    if panel.agent_time is not None:
        timestamp, received = panel.agent_time
        now = timestamp + time.monotonic() - received
    for agent in panel.agents:
        panel.cards[agent["key"]].update(agent, now)
    return cast(bool, GLib.SOURCE_CONTINUE)


def update_hardware(panel: PanelView, snapshot: Wire) -> None:
    """Update the hardware meter widgets."""
    Gtk = panel.ui.gtk
    meters = hardware_meters(snapshot)
    names = [meter.label for meter in meters]
    if names != list(panel.hardware_widgets):
        for widget, unused_value, unused_bar in panel.hardware_widgets.values():
            panel.hardware.remove(widget.get_parent())
        panel.hardware_widgets.clear()
        for name in names:
            widget = box(panel.ui, vertical=True, spacing=0)
            widget.add_css_class("panel-metric")
            widget.append(label(panel.ui, name, "dim-label", "panel-compact"))
            value = label(panel.ui, "", "numeric")
            widget.append(value)
            bar = Gtk.LevelBar(min_value=0, max_value=1)
            bar.add_css_class("panel-meter")
            widget.append(bar)
            panel.hardware.append(widget)
            panel.hardware_widgets[name] = widget, value, bar
    for meter in meters:
        unused_widget, value, bar = panel.hardware_widgets[meter.label]
        fill(value, meter.text)
        value.set_css_classes(["numeric", "panel-warning"] if meter.warning else ["numeric"])
        if meter.warning:
            bar.add_css_class("warm")
        else:
            bar.remove_css_class("warm")
        bar.set_value(meter.fraction)
    panel.hardware.set_visible(bool(meters))


def update_status(panel: PanelView) -> None:
    """Render agent counts, journal count and connection status."""
    states = [agent_state(agent)[0] for agent in panel.agents]
    count = len(states) - states.count("ended")
    agents = f"{count} {'agente' if count == 1 else 'agenti'}"
    working, waiting = states.count("working"), states.count("waiting")
    diary_count = panel.journal_count
    if diary_count is None:
        diary = "diario non leggibile"
    else:
        number = f"{diary_count:,}".replace(",", " ")
        diary = f"diario: {number} {'operazione' if diary_count == 1 else 'operazioni'} oggi"
    summary = f"{agents} · {working} al lavoro · {waiting} in attesa"
    if panel.notice and time.monotonic() < panel.notice_until:
        fill(panel.status_line, panel.notice)
        panel.status_line.set_css_classes(["panel-warning", "panel-compact"])
        return
    panel.status_line.set_css_classes(["dim-label", "panel-compact"])
    fill(panel.status_line, f"{summary} · {diary} · {panel.status}")


def show_notice(panel: PanelView, text: str, seconds: float = 8) -> None:
    """Show a temporary status-line message."""
    panel.notice, panel.notice_until = text, time.monotonic() + seconds
    panel.update_status()
