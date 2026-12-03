"""The list of recordings: files on disk joined with what the journal knows about them.

python3 -m unittest tests.test_videos
"""

import os
import sys
import tempfile
import unittest
from datetime import date, datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pcctl import panel, videos  # noqa: E402


def record(t, action, path, agent="claude", pid=7, **d):
    e = {"t": t, "op": "record", "d": dict(d, action=action, path=path)}
    if agent:
        e.update(agent=agent, key=f"{agent}:{pid}", cwd="/home/me/project")
    return e


class Library(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = os.path.join(self.tmp.name, "pcctl")
        os.mkdir(self.dir)

    def tearDown(self):
        self.tmp.cleanup()

    def file(self, name, size=1000, mtime=None, folder=None):
        path = os.path.join(folder or self.dir, name)
        with open(path, "wb") as f:
            f.write(b"x" * size)
        if mtime is not None:
            os.utime(path, (mtime, mtime))
        return path

    def test_files_and_journal_are_joined(self):
        a = self.file("a.mp4", 2_500_000)
        self.file("b.webm", mtime=5000)
        self.file("notes.txt")
        known = videos.notes(
            [
                record(100.0, "start", a, monitor=1, size=[1920, 1080], codec="h264 (nvenc)", fps=30),
                record(112.0, "stop", a, seconds=12.3, frames=200, reason="requested"),
                {"t": 1.0, "op": "click", "d": {}},
            ]
        )
        found = videos.library(self.dir, known)
        self.assertEqual([v["name"] for v in found], ["b.webm", "a.mp4"])  # newest first
        v = found[1]
        self.assertEqual(
            (v["t"], v["who"], v["agent"], v["seconds"], v["bytes"], v["monitor"], v["active"]),
            (100.0, "claude:7", "claude", 12.3, 2_500_000, 1, False),
        )
        self.assertEqual(videos.facts(v), ["monitor 1", "1920×1080", "h264 (nvenc)", "0:12", "2.5 MB"])
        self.assertEqual((found[0]["who"], found[0]["t"], found[0]["seconds"]), ("", 5000, None))
        self.assertEqual(videos.facts(found[0]), ["", "", "webm", "", "1 kB"])

    def test_recordings_elsewhere_deleted_ones_and_the_one_in_progress(self):
        elsewhere = self.file("demo.mp4", folder=self.tmp.name)
        gone = os.path.join(self.tmp.name, "gone.mp4")
        running = self.file("now.mp4", size=0)
        self.file("empty.mp4", size=0)  # a failed start left it behind
        known = videos.notes(
            [
                record(10.0, "start", elsewhere, agent=None),
                record(20.0, "start", gone),
                record(30.0, "start", running, agent="codex", pid=9),
                record(40.0, "stop", elsewhere, agent=None, seconds=4.0),
            ]
        )
        found = videos.library(self.dir, known, active=[running])
        self.assertEqual(
            [(v["name"], v["who"], v["active"]) for v in found],
            [("now.mp4", "codex:9", True), ("demo.mp4", "manual", False)],
        )

    def test_a_stop_without_its_start_and_a_failed_start(self):
        path = self.file("x.mp4")
        known = videos.notes(
            [dict(record(50.0, "start", path), err="monitor busy"), record(60.0, "stop", path, seconds=10.0)]
        )
        self.assertEqual(known[path]["t"], 50.0)
        more = videos.notes([record(70.0, "start", path, agent="codex", pid=3)], known)
        self.assertIs(more, known)
        self.assertEqual(known[path]["who"], "codex:3")  # the same name, recorded again

    def test_missing_folder(self):
        self.assertEqual(videos.library(os.path.join(self.tmp.name, "nowhere")), [])
        self.assertEqual(videos.format_library([]), "No recordings.")

    def test_text(self):
        a = self.file("a.mp4", 300_000, mtime=1_795_960_000)
        text = videos.format_library(
            videos.library(
                self.dir,
                videos.notes(
                    [record(1_795_960_000.0, "start", a, monitor=0), record(1_795_960_005.0, "stop", a, seconds=5.0)]
                ),
            )
        )
        self.assertIn("claude:7", text)
        self.assertIn(a, text)
        self.assertIn("monitor 0 · mp4 · 0:05 · 0.3 MB", text)
        self.assertEqual((videos.clock(3725), videos.clock(59.6), videos.clock(None)), ("1:02:05", "1:00", ""))
        self.assertEqual((videos.megabytes(2.5e9), videos.megabytes(900)), ("2.50 GB", "1 kB"))


class PanelSide(unittest.TestCase):
    def test_filter_time_and_row_identity(self):
        v = {
            "path": "/v/a.mp4",
            "name": "a.mp4",
            "who": "codex:9",
            "bytes": 5,
            "seconds": 2.0,
            "active": False,
            "t": datetime(2026, 11, 28, 21, 32).timestamp(),
        }
        self.assertTrue(panel.video_matches(v))
        self.assertTrue(panel.video_matches(v, agent="codex:9", search="A.MP"))
        self.assertFalse(panel.video_matches(v, agent="claude:1"))
        self.assertFalse(panel.video_matches(v, search="webm"))
        self.assertEqual(panel.video_when(v, today=date(2026, 11, 28)), "21:32")
        self.assertEqual(panel.video_when(v, today=date(2026, 11, 29)), "28 nov 21:32")
        self.assertEqual(panel.video_when({}), "—")
        self.assertNotEqual(panel.video_key(v), panel.video_key(dict(v, bytes=6)))


if __name__ == "__main__":
    unittest.main()
