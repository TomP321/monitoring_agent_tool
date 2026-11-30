"""The monitor's copy of the sandbox's records only grows, and says when a source was cut or removed."""

import importlib.machinery
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


def load(src, store):
    os.environ.update(SANDBOX_MONITOR_SOURCE=src, SANDBOX_MONITOR_STORE=store, PCCTL_ROOT=ROOT)
    loader = importlib.machinery.SourceFileLoader("sandbox_monitor", os.path.join(ROOT, "sandbox/image/bin/sandbox-monitor"))
    spec = importlib.util.spec_from_loader("sandbox_monitor", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    mod.say = lambda *_a: None
    return mod


class MonitorTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.src, self.store = os.path.join(self.tmp, "home"), os.path.join(self.tmp, "store")
        os.makedirs(os.path.join(self.src, "Videos", "pcctl", "watch"))
        os.makedirs(self.store)
        self.m = load(self.src, self.store)
        self.log = os.path.join(self.src, "activity.jsonl")

    def copied(self, name="journal"):
        folder = os.path.join(self.store, name)
        return "".join(open(os.path.join(folder, n)).read() for n in sorted(os.listdir(folder)) if n.endswith(".jsonl"))

    def events(self):
        try:
            return [json.loads(x)["event"] for x in open(os.path.join(self.store, "events.jsonl"))]
        except OSError:
            return []

    def test_lines_survive_rotation_truncation_and_removal(self):
        t = self.m.Tail("journal", self.log)
        with open(self.log, "w") as f:
            f.write('{"n": 1}\n{"n": 2}\n{"n": 3')            # the third line is not finished yet
        t.poll(); t.poll()
        self.assertEqual(self.copied(), '{"n": 1}\n{"n": 2}\n')
        with open(self.log, "a") as f:
            f.write('}\n')
        t.poll()
        self.assertEqual(self.copied().count("\n"), 3)
        os.replace(self.log, self.log + ".1")                  # rotation: a new file takes the name
        with open(self.log, "w") as f:
            f.write('{"n": 4}\n')
        t.poll(); t.poll()
        self.assertIn('{"n": 4}', self.copied())
        self.assertEqual(self.events(), [])
        with open(self.log, "w") as f:                         # rewritten shorter: history "cleaned up"
            f.write('{}\n')
        t.poll(); t.poll()
        self.assertIn("source_truncated", self.events())
        os.unlink(self.log); os.unlink(self.log + ".1")        # and then deleted outright
        t.poll()
        self.assertIn("source_removed", self.events())
        for n in (1, 2, 3, 4):                                 # everything that was ever written is still here
            self.assertIn(f'{{"n": {n}}}', self.copied())

    def test_restart_does_not_copy_twice(self):
        with open(self.log, "w") as f:
            f.write('{"n": 1}\n')
        t = self.m.Tail("journal", self.log)
        t.poll(); t.poll()
        t2 = self.m.Tail("journal", self.log)                  # the monitor container restarted
        with open(self.log, "a") as f:
            f.write('{"n": 2}\n')
        t2.poll(); t2.poll()
        self.assertEqual(self.copied(), '{"n": 1}\n{"n": 2}\n')

    def test_videos_are_kept_when_the_original_goes(self):
        v = self.m.Videos()
        seg = os.path.join(self.src, "Videos", "pcctl", "watch", "watch-1.mp4")
        with open(seg, "wb") as f:
            f.write(b"x" * 1000)
        v.poll()
        kept = os.path.join(self.store, "videos", "watch", "watch-1.mp4")
        self.assertEqual(os.path.getsize(kept), 1000)
        self.assertTrue(v.alive)
        os.unlink(seg)
        v.poll()
        self.assertEqual(os.path.getsize(kept), 1000)
        self.assertIn("video_removed_while_recording", self.events())
        self.assertIn("screen_recording_silent", self.events())


if __name__ == "__main__":
    unittest.main()
