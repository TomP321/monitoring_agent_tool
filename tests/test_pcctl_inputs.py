"""Keyboard mappings and shell requests exercised without a desktop."""

import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from pcctl import keys, shell


class KeysTest(unittest.TestCase):
    def test_builtin_combinations_do_not_import_gdk(self):
        with patch.object(keys, "keyval_library") as library:
            self.assertEqual(
                keys.parse_combo("ctrl+Shift+C"), ([("Control_L", 0xFFE3), ("Shift_L", 0xFFE1)], ("c", 99))
            )
            self.assertEqual(
                keys.parse_sequence("alt+F4 Enter"), [([("Alt_L", 0xFFE9)], ("F4", 0xFFC1)), ([], ("Return", 0xFF0D))]
            )
            self.assertEqual(keys.parse_combo("ctrl++"), ([("Control_L", 0xFFE3)], ("plus", 43)))
            library.assert_not_called()

    def test_unicode_fallback_and_invalid_name(self):
        with patch.object(keys, "keyval_library", return_value=None):
            self.assertEqual(keys.char_keysym("€"), 0x010020AC)
            with self.assertRaisesRegex(keys.KeyError_, "unknown key name"):
                keys.name_keysym("UnknownKey")
            with self.assertRaisesRegex(keys.KeyError_, "not a modifier"):
                keys.parse_combo("a+b")


class ShellTest(unittest.TestCase):
    def test_requests_and_cache(self):
        bus = Mock()
        bus.call_sync.side_effect = [
            SimpleNamespace(unpack=lambda: ("{}",)),
            SimpleNamespace(unpack=lambda: (json.dumps({"version": 3}),)),
            SimpleNamespace(unpack=lambda: (json.dumps([{"id": 42, "title": "Example"}]),)),
            SimpleNamespace(unpack=lambda: (True,)),
        ]
        glib = SimpleNamespace(Error=RuntimeError, Variant=lambda signature, values: (signature, values))
        gio = SimpleNamespace(DBusCallFlags=SimpleNamespace(NONE=0))
        with (
            patch.object(shell, "import_module", side_effect=lambda name: glib if name.endswith("GLib") else gio),
            patch.object(shell.time, "monotonic", return_value=100),
        ):
            state = shell.Shell(bus)
            self.assertEqual(state.state(), {"version": 3})
            self.assertEqual(state.state(max_age=10), {"version": 3})
            self.assertEqual(state.find(match="example"), {"id": 42, "title": "Example"})
            self.assertTrue(state.activate(42))
        self.assertEqual(
            [call.args[3] for call in bus.call_sync.call_args_list],
            ["GetState", "GetState", "ListWindows", "ActivateWindow"],
        )
        self.assertEqual(bus.call_sync.call_args.args[4], ("(u)", (42,)))


class ConfigurationTest(unittest.TestCase):
    def test_configuration_snapshot_and_legacy_mapping(self):
        import os
        import tempfile
        from pathlib import Path

        from pcctl import configuration

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "pcctl").mkdir()
            config_file = root / "pcctl" / "config.json"
            config_file.write_text('{"default_monitor": "HDMI-1", "journal": false, "unknown": 123}')
            with patch.dict(
                os.environ, {"XDG_CONFIG_HOME": str(root), "XDG_STATE_HOME": str(root), "XDG_RUNTIME_DIR": str(root)}
            ):
                settings = configuration.load()
                self.assertEqual(settings.config_file, config_file)
                self.assertEqual(settings["default_monitor"], "HDMI-1")
                self.assertFalse(settings.get("journal"))
                self.assertEqual(settings["record_fps"], 30)
                self.assertNotIn("unknown", settings)
                self.assertEqual(settings.socket, root / "pcctl" / "daemon.sock")
                config_file.write_text("not JSON")
                malformed = configuration.load()
                self.assertTrue(malformed.get("_config_error").startswith(str(config_file) + ": "))
                self.assertEqual(malformed["default_monitor"], 1)
                self.assertEqual(settings["default_monitor"], "HDMI-1")
