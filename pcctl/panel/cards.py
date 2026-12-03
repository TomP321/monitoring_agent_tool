"""GTK agent card construction."""

from .. import journal
from .agents import agent_state, agent_title, silence
from .common import Wire, age, elapsed, seconds_since
from .widgets import GtkModules, GtkObject, box, fill, label


def card_class(ui: GtkModules) -> GtkObject:
    """Build the concrete GTK toggle-button class."""
    Gtk = ui.gtk

    class AgentCard(Gtk.ToggleButton):  # type: ignore[misc, name-defined]
        """Agent summary toggle button."""

        def __init__(self, kind: str) -> None:
            super().__init__()
            self.add_css_class("panel-card")
            column = box(ui, vertical=True, spacing=5)
            self.set_child(column)
            title_line = box(ui, spacing=7)
            column.append(title_line)
            dot = Gtk.Box(valign=Gtk.Align.CENTER)
            dot.add_css_class("panel-dot")
            dot.add_css_class(kind)
            title_line.append(dot)
            self.title = label(ui, "", "panel-card-title", expand=True)
            title_line.append(self.title)
            self.screen = Gtk.Image.new_from_icon_name("video-display-symbolic")
            self.screen.set_tooltip_text("Sta usando lo schermo")
            title_line.append(self.screen)
            self.badge = label(ui, "", "panel-badge", "panel-compact")
            title_line.append(self.badge)

            self.identity = label(ui, "", "dim-label", "panel-compact")
            column.append(self.identity)
            self.parent = label(ui, "", "dim-label", "panel-compact")
            column.append(self.parent)
            self.waiting = label(ui, "", "panel-warning", lines=2)
            column.append(self.waiting)

            task_line = box(ui, spacing=7)
            column.append(task_line)
            self.task_line = task_line
            self.task = label(ui, "", expand=True)
            self.timer = label(ui, "", "numeric", "panel-compact")
            task_line.append(self.task)
            task_line.append(self.timer)
            self.prompt = label(ui, "", lines=2)
            column.append(self.prompt)
            self.silence = label(ui, "", "panel-warning", "panel-compact")
            column.append(self.silence)
            self.meta = label(ui, "", "dim-label", "panel-compact", lines=2)
            column.append(self.meta)
            self.state: str | None = None

        def update(self, agent: Wire, now: float | None) -> None:
            """Refresh the visible agent information."""
            state, title = agent_state(agent)
            if self.state != state:
                if self.state:
                    self.remove_css_class(self.state)
                    self.badge.remove_css_class(self.state)
                self.add_css_class(state)
                self.badge.add_css_class(state)
                self.state = state
            fill(self.title, agent_title(agent))
            fill(self.badge, title)
            self.screen.set_visible(bool(agent.get("desktop")))
            cwd = journal.short_path(agent.get("cwd"))
            fill(self.identity, " · ".join(value for value in (cwd, agent.get("model")) if value))
            parent = agent.get("parent")
            fill(self.parent, f"avviato da {parent}" if parent else "")
            waiting = agent.get("waiting")
            fill(self.waiting, " ".join(str(waiting).split()) if state == "waiting" and waiting else "")

            current = agent.get("current") if state != "ended" else None
            task = current or agent.get("last") or {}
            text = task.get("text") or task.get("op") or ""
            prefix = "▶ " if current else "✗ " if task.get("err") else ""
            fill(self.task, prefix + str(text) if text else "")
            self.task_line.set_visible(bool(text))
            self.task.set_css_classes(["dim-label"] if not current else [])
            if task.get("err") and not current:
                self.task.add_css_class("panel-error")
            fill(self.timer, elapsed(seconds_since(now, current.get("t"))) if current and now is not None else "")
            prompt = agent.get("prompt")
            fill(self.prompt, "«" + " ".join(str(prompt).split()) + "»" if prompt else "")
            fill(self.silence, silence(agent, now) if now is not None else "")

            counts = agent.get("counts") or {}
            parts = [age(seconds_since(now, agent.get("state_t"))) if now is not None else ""]
            names = {
                "shell": ("comando", "comandi"),
                "file": ("file", "file"),
                "desktop": ("desktop", "desktop"),
                "errors": ("errore", "errori"),
            }
            for key, (singular, plural) in names.items():
                count = counts.get(key)
                if count:
                    parts.append(f"{count} {singular if count == 1 else plural}")
            fill(self.meta, " · ".join(filter(None, parts)))

    return AgentCard
