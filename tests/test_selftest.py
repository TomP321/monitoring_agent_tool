"""Event log reading and polling without opening the fixture window."""

import tempfile
import unittest
from pathlib import Path

from pcctl.selftest import Log, read_events, wait_events


class TestEventLog(unittest.TestCase):
    def test_read_position_and_poll(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "events.jsonl"
            path.write_text('{"ev":"ready","width":100}\n')
            log = Log(path)
            self.assertEqual(read_events(log), [{"ev": "ready", "width": 100}])
            self.assertEqual(read_events(log), [])
            with path.open("a") as stream:
                stream.write('\n{"ev":"key","name":"a"}\n')
            self.assertEqual(wait_events(log, lambda events: bool(events)), [{"ev": "key", "name": "a"}])
            self.assertEqual(wait_events(log, lambda events: False, timeout=-1), [])
