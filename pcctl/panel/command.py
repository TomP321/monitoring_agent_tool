"""Panel command and optional GTK loading."""

import argparse
from importlib import import_module
from typing import cast

from .. import configuration
from .application import application
from .widgets import GtkModules


def main(argv: list[str] | None = None) -> int:
    """Parse panel arguments and run the GTK application."""
    parser = argparse.ArgumentParser(prog="pcctl panel", description="Mostra agenti, attività e carico hardware.")
    parser.add_argument("--demo", action="store_true", help="mostra dati dimostrativi")
    args = parser.parse_args(argv)

    gi = import_module("gi")

    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    gi.require_version("Gst", "1.0")
    ui = GtkModules(
        *(
            import_module("gi.repository." + name)
            for name in ("Adw", "Gdk", "Gio", "GLib", "GObject", "Gst", "Gtk", "Pango")
        )
    )

    ui.gst.init(None)
    return cast(int, application(ui, configuration.load(), demo=args.demo).run([]))
