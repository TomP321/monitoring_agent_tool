"""Screen recorder: the parts that need no desktop (where files go, limits, bookkeeping, text for agents).
The recording itself is exercised live: `pcctl record start -t 3 --wait` then `pcctl record frames`.

    python3 -m unittest tests.test_recorder
"""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pcctl import mcp, recorder  # noqa: E402
from pcctl.desktop import Desktop, DesktopError, Monitor  # noqa: E402


class FakeDesktop:
    """Two monitors, no session; recordings never reach the compositor in these tests."""

    sess = None
    pick = staticmethod(Desktop.pick)

    def read_layout(self):
        return [
            Monitor(0, "DP-1", "Main", 0, 0, 3840, 2160, 1.0, True),
            Monitor(1, "HDMI-1", "Side", 3840, 0, 1920, 1080, 1.0, False),
        ]


class Launched(recorder.Recorder):
    """A recorder whose pipeline is replaced by a note of what would have been launched."""

    def __init__(self, cfg):
        super().__init__(FakeDesktop(), cfg, lambda msg: None)
        self.launched = []

    def launch(self, rec, scale, chains):
        rec.codec = chains[0][0]
        self.launched.append((rec, scale, chains))

    def watch_recording(self, rec):
        pass


class Starting(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.r = Launched({"record_dir": self.dir.name})

    def tearDown(self):
        self.dir.cleanup()

    def test_defaults(self):
        info = self.r.start()
        rec, scale, chains = self.r.launched[0]
        self.assertEqual(
            (info["id"], info["monitor"], info["width"], info["height"], info["fps"], info["limit_s"]),
            ("r1", 0, 3840, 2160, 30, 1800.0),
        )
        self.assertEqual((scale, [c for c, _ in chains], info["format"], info["codec"]), ("", ["vp8"], "webm", "vp8"))
        self.assertIn("vp8enc name=enc cpu-used=16 max-quantizer=30 ", chains[0][1])
        self.assertTrue(info["active"])
        self.assertEqual(os.path.dirname(info["path"]), self.dir.name)
        self.assertRegex(os.path.basename(info["path"]), r"^screen-\d{8}-\d{6}-m0\.webm$")

    def test_requested_settings_are_clamped(self):
        r = Launched({"record_dir": self.dir.name, "record_max_s": 120, "record_quantizer": 99})
        info = r.start(monitor="hdmi-1", fps=500, seconds=3600, max_side=1280)
        self.assertEqual(
            (info["monitor"], info["fps"], info["limit_s"], info["width"], info["height"]), (1, 60, 120.0, 1280, 720)
        )
        self.assertEqual(r.launched[0][1], "videoscale ! video/x-raw,width=1280,height=720 ! ")
        self.assertIn("max-quantizer=63 ", r.launched[0][2][0][1])
        self.assertEqual(r.start(monitor=0, seconds=5, max_side=5000)["limit_s"], 5.0)  # never upscaled
        self.assertEqual(r.launched[1][1], "")

    def test_mp4_by_name_by_request_and_by_setting(self):
        a = self.r.start(path=os.path.join(self.dir.name, "demo.mp4"))
        self.assertEqual((a["format"], a["path"]), ("mp4", os.path.join(self.dir.name, "demo.mp4")))
        self.assertTrue(a["codec"].startswith("h264 ("))
        b = self.r.start(monitor=1, format="mp4")
        self.assertRegex(os.path.basename(b["path"]), r"^screen-\d{8}-\d{6}-m1\.mp4$")
        r = Launched({"record_dir": self.dir.name, "record_format": "mp4"})
        self.assertEqual(r.start()["format"], "mp4")
        self.assertEqual(r.start(monitor=1, path=os.path.join(self.dir.name, "x.webm"))["format"], "webm")
        with self.assertRaises(DesktopError):
            Launched({"record_dir": self.dir.name}).start(format="avi")

    def test_h264_encoders_in_order_of_preference(self):
        chains = recorder.encoder_chains("mp4", 30, 8, 30, 23, 60, available=lambda name: True)
        self.assertEqual([c for c, _ in chains], ["h264 (nvenc)", "h264 (openh264)"])
        for _codec, chain in chains:  # a file that stays playable if the recording is cut short
            self.assertIn("mp4mux reserved-max-duration=90000000000 reserved-moov-update-period=1000000000", chain)
            self.assertIn(" name=enc ", chain)
        self.assertIn("qp-const=23 gop-size=120", chains[0][1])
        only = recorder.encoder_chains("mp4", 30, 8, 30, 23, 60, available=lambda name: name == "openh264enc")
        self.assertEqual([c for c, _ in only], ["h264 (openh264)"])
        forced = recorder.encoder_chains("mp4", 30, 8, 30, 23, 60, prefer="openh264", available=lambda name: True)
        self.assertEqual([c for c, _ in forced], ["h264 (openh264)"])
        with self.assertRaises(DesktopError):
            recorder.encoder_chains("mp4", 30, 8, 30, 23, 60, available=lambda name: False)

    def test_odd_sizes_are_made_even_for_h264(self):
        r = Launched({"record_dir": self.dir.name})
        r.desktop.read_layout = lambda: [Monitor(0, "X-1", "Odd", 0, 0, 1367, 769, 1.0, True)]
        info = r.start(format="mp4")
        self.assertEqual((info["width"], info["height"]), (1366, 768))
        self.assertEqual(r.launched[0][1], "videoscale ! video/x-raw,width=1366,height=768 ! ")

    def test_one_recording_per_monitor(self):
        self.r.start(monitor=0)
        with self.assertRaisesRegex(DesktopError, "already being recorded"):
            self.r.start(monitor=0)
        self.assertEqual(self.r.start(monitor=1)["id"], "r2")
        self.assertEqual([x["id"] for x in self.r.status()["active"]], ["r1", "r2"])

    def test_bad_requests(self):
        for kwargs, msg in (
            ({"monitor": 5}, "out of range"),
            ({"monitor": "VGA-9"}, "unknown monitor"),
            ({"fps": "fast"}, "must be numbers"),
            ({"seconds": -1}, "positive"),
        ):
            with self.assertRaisesRegex(DesktopError, msg):
                self.r.start(**kwargs)
        self.assertEqual(self.r.launched, [])

    def test_explicit_path(self):
        want = os.path.join(self.dir.name, "demo")
        self.assertEqual(self.r.start(path=want)["path"], want + ".webm")
        open(want + "2.webm", "w").close()
        with self.assertRaisesRegex(DesktopError, "already exists"):
            self.r.start(monitor=1, path=want + "2.webm")
        with self.assertRaisesRegex(DesktopError, "does not exist"):
            self.r.start(monitor=1, path=os.path.join(self.dir.name, "nowhere", "x.webm"))

    def test_same_second_gets_a_new_name(self):
        first = self.r.start(monitor=0)["path"]
        open(first, "w").close()
        self.r.active.clear()
        second = self.r.start(monitor=0)["path"]
        self.assertNotEqual(first, second)
        self.assertTrue(second.endswith(".webm"))

    def test_a_failed_launch_leaves_nothing_behind(self):
        def boom(rec, scale, quantizer):
            open(rec.path, "w").close()
            raise DesktopError("no stream")

        self.r.launch = boom
        with self.assertRaisesRegex(DesktopError, "no stream"):
            self.r.start()
        self.assertEqual((self.r.status()["active"], os.listdir(self.dir.name)), ([], []))

    def test_find(self):
        with self.assertRaisesRegex(DesktopError, "no recording is running"):
            self.r.find()
        self.r.start(monitor=0)
        self.assertEqual(self.r.find().id, "r1")
        self.r.start(monitor=1)
        with self.assertRaisesRegex(DesktopError, "say which"):
            self.r.find()
        self.assertEqual(self.r.find("r2").id, "r2")
        with self.assertRaisesRegex(DesktopError, "no recording 'r7'; known: r1, r2"):
            self.r.find("r7")

    def test_finishing_moves_it_to_the_finished_list_and_reports(self):
        seen = []
        self.r.on_finish = seen.append
        self.r.start(monitor=0, who={"kind": "codex", "key": "codex:20"})
        rec = self.r.find()
        self.r.finish(rec, "time limit")
        st = self.r.status()
        self.assertEqual((st["active"], [x["id"] for x in st["finished"]], seen), ([], ["r1"], [rec]))
        info = self.r.stop()  # asking again returns what happened, it does not fail
        self.assertEqual(
            (info["reason"], info["active"], info["already_stopped"], info["agent"]),
            ("time limit", False, True, "codex:20"),
        )


class DefaultMonitor(unittest.TestCase):
    """Which monitor an agent gets when it names none."""

    def choose(self, default, sel=None, count=2):
        d = Desktop.__new__(Desktop)
        d.cfg = {"default_monitor": default}
        return d.choose(FakeDesktop().read_layout()[:count], sel).index

    def test_the_configured_one(self):
        self.assertEqual(self.choose(1), 1)
        self.assertEqual(self.choose("hdmi-1"), 1)
        self.assertEqual(self.choose(0), 0)
        self.assertEqual(self.choose(None), 0)

    def test_a_named_monitor_wins(self):
        self.assertEqual(self.choose(1, 0), 0)
        self.assertEqual(self.choose(0, "HDMI-1"), 1)
        with self.assertRaises(DesktopError):
            self.choose(1, 7)

    def test_a_default_that_does_not_exist_is_the_primary(self):
        self.assertEqual(self.choose(1, count=1), 0)
        self.assertEqual(self.choose("DP-9"), 0)
        self.assertEqual(self.choose("nonsense"), 0)

    def test_a_recording_without_a_monitor_goes_to_the_default(self):
        with tempfile.TemporaryDirectory() as folder:
            r = Launched({"record_dir": folder})
            r.desktop.cfg = {"default_monitor": 1}
            r.desktop.choose = lambda mons, sel=None: Desktop.choose(r.desktop, mons, sel)
            self.assertEqual(r.start()["monitor"], 1)
            self.assertEqual(r.start(monitor=0)["monitor"], 0)


class Frames(unittest.TestCase):
    def test_missing_or_unreadable_file(self):
        with self.assertRaisesRegex(DesktopError, "no such file"):
            recorder.frames("/nonexistent/video.webm")
        with tempfile.NamedTemporaryFile(suffix=".webm") as f:
            f.write(b"this is not a video")
            f.flush()
            with self.assertRaisesRegex(DesktopError, "cannot read .* as a video"):
                recorder.frames(f.name)


class Text(unittest.TestCase):
    INFO = {
        "id": "r1",
        "monitor": 0,
        "seconds": 3.6,
        "limit_s": 60.0,
        "frames": 49,
        "bytes": 2_340_000,
        "path": "/v/a.webm",
        "width": 1280,
        "height": 720,
    }

    def test_format_recording(self):
        self.assertEqual(
            mcp.format_recording(dict(self.INFO, active=True)),
            "Recording r1 is running: monitor 0, 3.6 s so far of at most 60 s, 49 frames, 2.3 MB -> /v/a.webm",
        )
        self.assertEqual(
            mcp.format_recording(dict(self.INFO, active=False, reason="time limit")),
            "Recording r1 ended (time limit): 3.6 s of monitor 0, 1280x720, 49 frames, 2.3 MB -> /v/a.webm",
        )
        text = mcp.format_recording(
            dict(self.INFO, active=False, reason="error", error="disk gone", already_stopped=True)
        )
        self.assertIn("had already ended (error)", text)
        self.assertTrue(text.endswith("Error: disk gone"))

    def test_a_client_can_get_screenshots_only_on_request(self):
        off, on = {"PCCTL_FEEDBACK_SCREENSHOT": "0"}, {"PCCTL_FEEDBACK_SCREENSHOT": "1"}
        self.assertEqual(
            (
                mcp.feedback_default({}, {}),
                mcp.feedback_default({}, off),
                mcp.feedback_default({"feedback_screenshot": False}, {}),
                mcp.feedback_default({"feedback_screenshot": False}, on),
            ),
            (True, False, False, True),
        )
        self.assertIn(mcp.LOOK_ALWAYS, mcp.INSTRUCTIONS)
        self.assertEqual(mcp.for_client(mcp.INSTRUCTIONS, {}, {}), mcp.INSTRUCTIONS)
        told = mcp.for_client(mcp.INSTRUCTIONS, {}, off)
        self.assertIn(mcp.LOOK_ON_REQUEST, told)
        self.assertNotIn("Every action returns a fresh screenshot", told)
        click = next(t for t in mcp.for_client(mcp.TOOLS, {}, off) if t["name"] == "click")
        self.assertIn("default false", click["inputSchema"]["properties"]["screenshot"]["description"])
        self.assertIs(mcp.for_client(mcp.TOOLS, {}, {}), mcp.TOOLS)

    def test_tool_is_advertised(self):
        tool = next(t for t in mcp.TOOLS if t["name"] == "record")
        self.assertEqual(tool["inputSchema"]["properties"]["action"]["enum"], ["start", "stop", "status", "frames"])
        self.assertEqual(tool["inputSchema"]["required"], ["action"])


if __name__ == "__main__":
    unittest.main()
