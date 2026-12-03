"""Construct the panel against fake GTK widgets, with all worker starts intercepted."""

import tempfile
import unittest
from unittest.mock import Mock, patch

from pcctl import configuration
from pcctl.panel.application import application
from pcctl.panel.widgets import GtkModules


class PanelWidgetContracts(unittest.TestCase):
    def test_window_assembly_without_gtk(self):
        created = []

        class Widget:
            def __init__(self, *args, **kwargs):
                self.application = kwargs.get("application")
                if kwargs.get("title") == "Agenti":
                    created.append(self)

            def __getattr__(self, name):
                method = Mock()
                setattr(self, name, method)
                return method

            def get_application(self):
                return self.application

        adw, gdk, gio, glib, gobject, gst, gtk, pango = [Mock() for _ in range(8)]
        adw.ApplicationWindow = Widget
        gobject.Object = Widget
        gtk.ToggleButton = Widget
        gtk.STYLE_PROVIDER_PRIORITY_USER = 800
        gst.ElementFactory.make.return_value = None
        app = adw.Application.return_value
        app.get_active_window.return_value = None
        modules = GtkModules(adw, gdk, gio, glib, gobject, gst, gtk, pango)
        with (
            tempfile.TemporaryDirectory() as home,
            patch.dict("os.environ", {"HOME": home, "XDG_CONFIG_HOME": home, "XDG_STATE_HOME": home}),
            patch("pcctl.panel.window.threading.Thread") as thread,
        ):
            settings = configuration.load()
            built = application(modules, settings, demo=True)
            self.assertIs(built, app)
            self.assertEqual(adw.Application.call_args.kwargs["application_id"], "local.pcctl.Panel.Demo")
            name, activate = app.connect.call_args.args
            self.assertEqual(name, "activate")
            activate(app)
            window = created[0]
            self.assertEqual(len(created), 1)
            self.assertTrue(window.demo)
            self.assertFalse(window.player.ok)
            self.assertEqual(window.status, "connessione al demone…")
            self.assertEqual(thread.call_count, 2)
            window.receive_daemon([], None, {}, "fixture")
            self.assertEqual(window.status, "fixture")
            self.assertTrue(window.follow)
            self.assertFalse(window.close_panel())
            self.assertTrue(window.stop.is_set())
            self.assertTrue(window.wake_videos.is_set())
