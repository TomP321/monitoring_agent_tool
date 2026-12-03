"""GTK library bindings and widget construction primitives."""

from dataclasses import dataclass
from types import ModuleType
from typing import Any

type GtkObject = Any


@dataclass(frozen=True)
class GtkModules:
    """Modules loaded for one GTK application."""

    adw: ModuleType
    gdk: ModuleType
    gio: ModuleType
    glib: ModuleType
    gobject: ModuleType
    gst: ModuleType
    gtk: ModuleType
    pango: ModuleType


def box(ui: GtkModules, *, vertical: bool = False, spacing: int = 0) -> GtkObject:
    """Create a GTK box in the selected orientation."""
    Gtk = ui.gtk
    return Gtk.Box(orientation=Gtk.Orientation.VERTICAL if vertical else Gtk.Orientation.HORIZONTAL, spacing=spacing)


def margins(widget: GtkObject, horizontal: int, vertical: int) -> None:
    """Set consistent horizontal and vertical widget margins."""
    widget.set_margin_start(horizontal)
    widget.set_margin_end(horizontal)
    widget.set_margin_top(vertical)
    widget.set_margin_bottom(vertical)


def label(ui: GtkModules, text: str = "", *classes: str, lines: int = 1, expand: bool = False) -> GtkObject:
    """Create a styled, bounded panel label."""
    Gtk, Pango = ui.gtk, ui.pango
    widget = Gtk.Label(label=text, xalign=0, hexpand=expand, ellipsize=Pango.EllipsizeMode.END)
    if lines > 1:
        widget.set_wrap(True)
        widget.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        widget.set_max_width_chars(32)
        widget.set_lines(lines)
    else:
        widget.set_single_line_mode(True)
    for name in classes:
        widget.add_css_class(name)
    return widget


def scroller(ui: GtkModules, child: GtkObject) -> GtkObject:
    """Create a vertically scrolling view."""
    Gtk = ui.gtk
    return Gtk.ScrolledWindow(child=child, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)


def fill(widget: GtkObject, text: str) -> None:
    """Set label text and hide empty labels."""
    widget.set_text(text.replace("\x00", "�"))
    widget.set_visible(bool(text))
