"""Activity journal: writing and rotation, what a request turns into, reading back, filters, rendering.

python3 -m unittest tests.test_journal
"""

import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pcctl import journal  # noqa: E402


def entry(t, op="click", agent="claude", pid=10, **extra):
    e = {"t": t, "op": op, "req": 1}
    if agent:
        e.update(agent=agent, key=f"{agent}:{pid}")
    e.update(extra)
    return e


class Writing(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "activity.jsonl")

    def tearDown(self):
        self.dir.cleanup()

    def test_appends_private_json_lines(self):
        j = journal.Journal({}, path=self.path)
        j.write(entry(1.0, d={"text": "ciao è €"}))
        j.write(entry(2.0, op="key"))
        self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o600)
        with open(self.path, encoding="utf-8") as f:
            lines = [json.loads(line) for line in f]
        self.assertEqual([e["op"] for e in lines], ["click", "key"])
        self.assertEqual(lines[0]["d"]["text"], "ciao è €")

    def test_disabled_writes_nothing(self):
        journal.Journal({"journal": False}, path=self.path).write(entry(1.0))
        self.assertFalse(os.path.exists(self.path))

    def test_rotation_keeps_the_configured_number_of_files_in_order(self):
        j = journal.Journal({"journal_max_mb": 0.01, "journal_keep": 2}, path=self.path)
        for i in range(600):
            j.write(entry(float(i), d={"pad": "x" * 60}))
        names = journal.files(self.path)
        self.assertEqual(
            [os.path.basename(n) for n in names], ["activity.jsonl.2", "activity.jsonl.1", "activity.jsonl"]
        )
        self.assertFalse(os.path.exists(self.path + ".3"))
        for n in names:
            self.assertLessEqual(os.path.getsize(n), 10_000)
        got = [e["t"] for e in journal.collect(path=self.path)]
        self.assertEqual(got, sorted(got))
        self.assertEqual(got[-1], 599.0)
        self.assertEqual([e["t"] for e in journal.collect(limit=3, path=self.path)], [597.0, 598.0, 599.0])

    def test_keep_zero_starts_over(self):
        j = journal.Journal({"journal_max_mb": 0.01, "journal_keep": 0}, path=self.path)
        for i in range(300):
            j.write(entry(float(i), d={"pad": "x" * 60}))
        self.assertEqual(journal.files(self.path), [self.path])

    def test_unwritable_journal_warns_once_and_never_raises(self):
        warnings = []
        j = journal.Journal({}, path=os.path.join(self.dir.name, "missing", "activity.jsonl"), warn=warnings.append)
        j.write(entry(1.0))
        j.write(entry(2.0))
        self.assertEqual(len(warnings), 1)
        self.assertTrue(j.failing)

    def test_concurrent_writers_do_not_tear_lines(self):
        j = journal.Journal({}, path=self.path)
        threads = [
            threading.Thread(target=lambda n=n: [j.write(entry(n * 1000.0 + i)) for i in range(200)]) for n in range(4)
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        with open(self.path, encoding="utf-8") as f:
            self.assertEqual(len([json.loads(line) for line in f]), 800)

    def test_broken_lines_are_skipped(self):
        with open(self.path, "w", encoding="utf-8") as f:
            f.write('{"t": 1, "op": "click"}\nnot json\n{"no": "op"}\n{"t": 2, "op": "key"}\n{"t": 3, "op": "ty')
        self.assertEqual([e["op"] for e in journal.collect(path=self.path)], ["click", "key"])

    def test_follow_sees_new_lines_and_survives_rotation(self):
        j = journal.Journal({"journal_max_mb": 0.01, "journal_keep": 1}, path=self.path)
        j.write(entry(0.0))
        seen, stop = [], threading.Event()

        def run():
            for e in journal.follow(self.path, poll=0.02):
                seen.append(e["t"])
                if stop.is_set():
                    return

        t = threading.Thread(target=run, daemon=True)
        t.start()
        time.sleep(0.1)
        for i in range(1, 201):  # enough to rotate at least once
            j.write(entry(float(i), d={"pad": "x" * 60}))
            if i % 20 == 0:
                time.sleep(0.06)  # a reader polls: bursts between two polls are caught up
        deadline = time.time() + 3
        while len(seen) < 200 and time.time() < deadline:
            time.sleep(0.05)
        stop.set()
        self.assertTrue(os.path.exists(self.path + ".1"))
        self.assertEqual(seen, [float(i) for i in range(1, 201)])


class Tailing(unittest.TestCase):
    """The non-blocking reader used by the panel."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "activity.jsonl")

    def tearDown(self):
        self.dir.cleanup()

    def test_only_what_is_appended_after_it_started(self):
        j = journal.Journal({}, path=self.path)
        j.write(entry(1.0))
        tail = journal.Tailer(self.path)
        self.assertEqual(tail.poll(), [])
        j.write(entry(2.0, op="shell", d={"cmd": "ls"}))
        j.write(entry(3.0, op="key"))
        self.assertEqual([e["t"] for e in tail.poll()], [2.0, 3.0])
        self.assertEqual(tail.poll(), [])
        tail.close()

    def test_half_written_lines_wait_for_their_end(self):
        tail = journal.Tailer(self.path)  # the file does not exist yet
        self.assertEqual(tail.poll(), [])
        line = json.dumps(entry(5.0))
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(line[:20])
            f.flush()
            self.assertEqual(tail.poll(), [])
            f.write(line[20:] + "\nnot json\n")
        self.assertEqual([e["t"] for e in tail.poll()], [5.0])
        tail.close()

    def test_rotation_loses_nothing(self):
        j = journal.Journal({"journal_max_mb": 0.01, "journal_keep": 2}, path=self.path)
        tail = journal.Tailer(self.path)
        seen = []
        for i in range(400):  # about 30 kB through a 10 kB journal
            j.write(entry(float(i), d={"text": "x" * 40}))
            if i % 7 == 0:
                seen += [e["t"] for e in tail.poll()]
        seen += [e["t"] for e in tail.poll()]
        tail.close()
        self.assertEqual(seen, [float(i) for i in range(400)])

    def test_from_start(self):
        journal.Journal({}, path=self.path).write(entry(1.0))
        tail = journal.Tailer(self.path, from_start=True)
        self.assertEqual([e["t"] for e in tail.poll()], [1.0])
        tail.close()


class Requests(unittest.TestCase):
    def test_screenshot(self):
        res = {
            "monitor": 1,
            "region": [0, 0, 1920, 1080],
            "monitor_size": [1920, 1080],
            "width": 1568,
            "height": 882,
            "bytes": 1234,
            "shell": {"focused": {"title": "Doc", "wm_class": "firefox"}},
        }
        op, d, focus = journal.request_entry("screenshot", {"monitor": 1}, res)
        self.assertEqual((op, d), ("screenshot", {"monitor": 1, "size": [1568, 882], "bytes": 1234}))
        self.assertEqual(focus, {"title": "Doc", "app": "firefox"})
        res["region"] = [10.4, 20, 300, 200]
        self.assertEqual(journal.request_entry("screenshot", {}, res)[1]["region"], [10, 20, 300, 200])

    def test_failed_screenshot_keeps_what_was_asked(self):
        op, d, focus = journal.request_entry("screenshot", {"monitor": 7, "path": "/tmp/a.png"}, None)
        self.assertEqual((op, d, focus), ("screenshot", {"monitor": 7, "path": "/tmp/a.png"}, None))

    def test_clipboard(self):
        self.assertEqual(journal.request_entry("clipboard_get", {}, {"text": "abc"})[1], {"kind": "text", "chars": 3})
        self.assertEqual(journal.request_entry("clipboard_get", {}, {"mimes": []})[1], {"kind": "empty"})
        self.assertEqual(
            journal.request_entry("clipboard_get", {}, {"image": "AAAA", "mime": "image/png"})[1],
            {"kind": "image/png", "bytes": 3},
        )
        self.assertEqual(
            journal.request_entry("clipboard_set", {"text": "secret"}, {"bytes": 6})[1], {"chars": 6, "text": "secret"}
        )
        self.assertEqual(
            journal.request_entry("clipboard_set", {"text": "secret"}, {"bytes": 6}, text=False)[1], {"chars": 6}
        )
        long = journal.request_entry("clipboard_set", {"text": "x" * 2000}, {})[1]
        self.assertEqual((long["chars"], len(long["text"])), (2000, journal.TEXT_LIMIT + 1))

    def test_windows(self):
        self.assertEqual(
            journal.request_entry("windows", {}, {"windows": [{}, {}]}),
            ("windows", {"action": "list", "count": 2}, None),
        )
        res = {"ok": True, "window": {"id": 5, "title": "Inbox", "wm_class": "thunderbird"}}
        self.assertEqual(
            journal.request_entry("windows", {"action": "move", "match": "inbox", "x": 10, "y": 20, "width": -1}, res),
            (
                "window",
                {"action": "move", "match": "inbox", "x": 10, "y": 20, "id": 5, "title": "Inbox", "app": "thunderbird"},
                None,
            ),
        )
        self.assertEqual(
            journal.request_entry("windows", {"action": "close", "match": "nope"}, None)[1],
            {"action": "close", "match": "nope"},
        )
        self.assertIs(
            journal.request_entry("windows", {"action": "focus", "id": 5}, {"ok": False, "window": {"id": 5}})[1][
                "applied"
            ],
            False,
        )

    def test_recording(self):
        res = {
            "id": "r2",
            "monitor": 1,
            "width": 1280,
            "height": 720,
            "fps": 20,
            "limit_s": 60.0,
            "path": "/v/a.webm",
            "active": True,
        }
        self.assertEqual(
            journal.request_entry("record", {"action": "start", "monitor": 1}, res),
            (
                "record",
                {
                    "action": "start",
                    "id": "r2",
                    "monitor": 1,
                    "size": [1280, 720],
                    "fps": 20,
                    "limit_s": 60.0,
                    "path": "/v/a.webm",
                },
                None,
            ),
        )
        self.assertEqual(
            journal.request_entry("record", {"action": "start", "monitor": 9, "path": "/x"}, None)[1],
            {"action": "start", "monitor": 9, "path": "/x"},
        )
        # a successful stop is written by the daemon when the file is closed, not by the request
        self.assertIsNone(journal.request_entry("record", {"action": "stop"}, {"id": "r2"}))
        self.assertEqual(
            journal.request_entry("record", {"action": "stop", "id": "r9"}, None)[1], {"action": "stop", "id": "r9"}
        )
        for action in ("status", "frames"):
            self.assertIsNone(journal.request_entry("record", {"action": action}, {}))

    def test_only_desktop_use_is_recorded(self):
        for method, params in (
            ("perf", {"kind": "changes"}),
            ("ping", {}),
            ("status", {}),
            ("monitors", {}),
            ("overlay", {"action": "show"}),
            ("session", {"action": "status"}),
        ):
            self.assertIsNone(journal.request_entry(method, params, {}), method)
        self.assertEqual(journal.request_entry("session", {"action": "close"}, {})[0], "session")
        self.assertEqual(journal.request_entry("shutdown", {}, {})[0], "shutdown")


class Filters(unittest.TestCase):
    NOW = time.mktime((2026, 11, 28, 18, 30, 0, 0, 0, -1))

    def at(self, *ymdhms):
        return time.mktime(tuple(ymdhms) + (0,) * (6 - len(ymdhms)) + (0, 0, -1))

    def test_parse_when(self):
        p = lambda s: journal.parse_when(s, now=self.NOW)  # noqa: E731
        self.assertEqual(p("30m"), self.NOW - 1800)
        self.assertEqual(p("2h"), self.NOW - 7200)
        self.assertEqual(p("3d"), self.NOW - 3 * 86400)
        self.assertEqual(p("90 s"), self.NOW - 90)
        self.assertEqual(p("today"), self.at(2026, 11, 28))
        self.assertEqual(p("Yesterday"), self.at(2026, 11, 27))
        self.assertEqual(p("16:05"), self.at(2026, 11, 28, 16, 5))
        self.assertEqual(p("2026-11-20"), self.at(2026, 11, 20))
        self.assertEqual(p("2026-11-20 09:15"), self.at(2026, 11, 20, 9, 15))
        self.assertEqual(p("2026-11-20T09:15:30"), self.at(2026, 11, 20, 9, 15, 30))
        for bad in ("", "soon", "25:99", "2026-13-40"):
            self.assertRaises(ValueError, p, bad)

    def test_filters(self):
        es = [
            entry(1, "screenshot"),
            entry(2, "click", focus={"title": "Mozilla Firefox", "app": "firefox"}),
            entry(3, "type", agent="codex", pid=20, d={"chars": 5, "text": "hello"}),
            entry(4, "key", agent=None, d={"keys": "ctrl+c"}),
            entry(5, "click", agent="claude", pid=11, err="boom"),
            entry(6, "windows"),
            entry(7, "clipboard_get"),
        ]
        pick = lambda **kw: [e["t"] for e in es if journal.make_filter(**kw)(e)]  # noqa: E731
        self.assertEqual(pick(), [1, 2, 3, 4, 5, 6, 7])
        self.assertEqual(pick(agent="claude"), [1, 2, 5, 6, 7])
        self.assertEqual(pick(agent="Claude:11"), [5])
        self.assertEqual(pick(agent="codex"), [3])
        self.assertEqual(pick(agent="manual"), [4])
        self.assertEqual(pick(ops="click, type"), [2, 3, 5])
        self.assertEqual(pick(acts=True), [2, 3, 4, 5])
        self.assertEqual(pick(errors=True), [5])
        self.assertEqual(pick(grep="FIREFOX"), [2])
        self.assertEqual(pick(grep="hello"), [3])
        self.assertEqual(pick(since=3, until=5), [3, 4, 5])


class Glide(unittest.TestCase):
    def test_a_gliding_move_says_so(self):
        e = entry(1.0, op="move", d={"monitor": 1, "x": 900, "y": 500, "glide_ms": 1500})
        self.assertEqual(journal.describe(e), "move pointer to 900,500 on monitor 1 (gliding for 1500 ms)")
        self.assertEqual(
            journal.describe(entry(1.0, op="move", d={"monitor": 0, "x": 1, "y": 2})), "move pointer to 1,2"
        )


class Kinds(unittest.TestCase):
    def test_filter_by_kind_and_acts(self):
        ops = ["prompt", "shell", "edit", "read", "screenshot", "click", "tool", "turn_end", "window", "search"]
        entries = [entry(float(i), op=op) for i, op in enumerate(ops)]

        def kept(**kw):
            return [e["op"] for e in entries if journal.make_filter(**kw)(e)]

        self.assertEqual(kept(kinds="shell,file"), ["shell", "edit"])
        self.assertEqual(kept(kinds=["desktop"]), ["click", "window"])
        self.assertEqual(kept(kinds="look"), ["read", "screenshot", "search"])
        self.assertEqual(kept(kinds="agent"), ["prompt", "turn_end"])
        self.assertEqual(kept(acts=True), ["shell", "edit", "click", "tool", "window"])
        self.assertEqual(kept(ops="shell", grep="LS"), [])

    def test_summary_counts_work_not_prompts(self):
        entries = [
            entry(0.0, op="prompt", d={"text": "go"}, cwd="/home/me/p"),
            entry(1.0, op="shell", d={"cmd": "make"}, err="exit code 2"),
            entry(2.0, op="edit", d={"path": "/home/me/p/a.py", "add": 1}),
            entry(3.0, op="edit", d={"path": "/home/me/p/a.py", "add": 2}),
            entry(4.0, op="edit", d={"path": "/home/me/p/b.py"}),
            entry(5.0, op="click", focus={"app": "firefox", "title": "x"}),
            entry(6.0, op="turn_end"),
        ]
        (run,) = journal.sessions(entries)
        self.assertEqual((run["total"], run["prompts"], run["errors"], run["end"]), (5, 1, 1, 6.0))
        self.assertEqual(dict(run["files"]), {"/home/me/p/a.py": 2, "/home/me/p/b.py": 1})
        text = journal.format_summary(entries)
        self.assertIn("5 operations (1 acting on the desktop), 1 prompt(s): 3 edit, 1 shell, 1 click", text)
        self.assertIn("changed 2 file(s): /home/me/p/a.py, /home/me/p/b.py", text)
        self.assertIn("acted in: firefox (1)", text)


class Rendering(unittest.TestCase):
    def test_describe(self):
        d = lambda op, **detail: journal.describe({"op": op, "d": detail})  # noqa: E731
        self.assertEqual(d("click", monitor=0, x=10, y=20, button="left", count=1), "click at 10,20")
        self.assertEqual(
            d("click", monitor=1, x=10, y=20, button="right", count=2, mods="ctrl"),
            "right double-click at 10,20 on monitor 1 holding ctrl",
        )
        self.assertEqual(d("move", monitor=0, x=1, y=2), "move pointer to 1,2")
        self.assertEqual(d("drag", monitor=0, button="left", **{"from": [1, 2], "to": [30, 40]}), "drag 1,2 → 30,40")
        self.assertEqual(d("scroll", dx=0, dy=3), "scroll down 3")
        self.assertEqual(d("scroll", dx=-2, dy=0, monitor=0, x=5, y=6), "scroll left 2 at 5,6")
        self.assertEqual(d("key", keys="ctrl+s", repeat=1), "key ctrl+s")
        self.assertEqual(d("key", keys="tab", repeat=4), "key tab ×4")
        self.assertEqual(d("type", chars=6, text="ciao\n!"), 'type "ciao\\n!"')
        self.assertEqual(d("type", chars=900, text="abc…"), 'type "abc…" (900 chars)')
        self.assertEqual(d("type", chars=6), "type 6 chars (text not recorded)")
        self.assertEqual(d("type", chars=3, text="😀😀😀", pasted=3), 'type "😀😀😀" via clipboard paste')
        self.assertEqual(
            d("type", chars=4, text="a€bc", pasted=1), 'type "a€bc" (1 of the characters via clipboard paste)'
        )
        self.assertEqual(d("screenshot", monitor=0, size=[1568, 882], bytes=1), "screenshot monitor 0 → 1568×882 px")
        self.assertEqual(
            d("screenshot", monitor=1, region=[1, 2, 30, 40], size=[30, 40]),
            "screenshot monitor 1 region 1,2 30×40 → 30×40 px",
        )
        self.assertEqual(d("clipboard_get", kind="text", chars=12), "read clipboard (text, 12 chars)")
        self.assertEqual(d("clipboard_set", chars=3, text="abc"), 'set clipboard "abc"')
        self.assertEqual(d("windows", action="list", count=4), "list windows (4 open)")
        self.assertEqual(
            d("window", action="close", id=5, title="Inbox", app="thunderbird"), 'window close: "Inbox" [thunderbird]'
        )
        self.assertEqual(d("window", action="move", match="x", x=1, y=2), 'window move: matching "x" x=1 y=2')
        self.assertEqual(d("session", action="close"), "desktop session close")
        self.assertEqual(
            d("record", action="start", id="r1", monitor=0, size=[1280, 720], fps=20, limit_s=60.0, path="/v/a.webm"),
            "start recording monitor 0 (1280×720, 20 fps, up to 60 s) → /v/a.webm",
        )
        self.assertEqual(
            d(
                "record",
                action="stop",
                id="r1",
                monitor=0,
                path="/v/a.webm",
                seconds=3.6,
                frames=49,
                bytes=2_340_000,
                reason="requested",
            ),
            "stop recording r1: 3.6 s, 49 frames, 2.3 MB → /v/a.webm",
        )
        self.assertTrue(
            d(
                "record",
                action="stop",
                id="r1",
                seconds=1800.0,
                frames=9,
                bytes=1,
                path="/v/a.webm",
                reason="time limit",
            ).endswith("→ /v/a.webm (time limit)")
        )
        self.assertEqual(d("record", action="stop"), "stop recording")
        self.assertIn("mystery", d("mystery", a=1))  # an operation this version does not know

    def test_line(self):
        e = entry(
            time.mktime((2026, 11, 28, 19, 12, 35, 0, 0, -1)),
            d={"x": 1, "y": 2},
            focus={"title": "New Tab", "app": "Google-chrome"},
            err="no such monitor",
        )
        self.assertEqual(
            journal.format_entry(e),
            "19:12:35  claude:10      click at 1,2  · Google-chrome — New Tab  ✗ no such monitor",
        )
        self.assertTrue(journal.format_entry(e, date=True).startswith("2026-11-28 19:12:35  "))
        self.assertIn("manual", journal.format_entry(entry(0, agent=None)))
        self.assertIn("\033[", journal.format_entry(e, color=True))
        long = journal.format_entry(entry(0, err="x" * 900))
        self.assertTrue(long.endswith("x" * 160 + "…"))

    def test_day_headers(self):
        day1 = time.mktime((2026, 11, 27, 23, 59, 0, 0, 0, -1))
        out = io.StringIO()
        journal.print_entries([entry(day1), entry(day1 + 30), entry(day1 + 120)], out=out)
        lines = out.getvalue().splitlines()
        self.assertEqual(
            [ln for ln in lines if ln.startswith("──")], ["── 2026-11-27 Friday ──", "── 2026-11-28 Saturday ──"]
        )
        self.assertEqual(len(lines), 5)

    def test_sessions_and_summary(self):
        es = [
            entry(0, "screenshot", cwd="/p"),
            entry(10, "click", focus={"app": "firefox", "title": "a"}),
            entry(20, "type", d={"chars": 7}, focus={"app": "firefox", "title": "a"}),
            entry(25, "click", agent="codex", pid=20, err="x"),
            entry(5000, "key", focus={"app": "gedit", "title": "b"}),
            entry(5010, "window", d={"action": "close", "app": "gedit"}),
        ]
        runs = journal.sessions(es)
        self.assertEqual([(r["who"], r["total"]) for r in runs], [("claude:10", 3), ("codex:20", 1), ("claude:10", 2)])
        first = runs[0]
        self.assertEqual(
            (first["cwd"], first["typed"], dict(first["apps"]), first["errors"]), ("/p", 7, {"firefox": 2}, 0)
        )
        self.assertEqual(runs[1]["errors"], 1)
        self.assertEqual(dict(runs[2]["apps"]), {"gedit": 2})
        text = journal.format_summary(es)
        self.assertIn("3 operations (2 acting on the desktop): 1 screenshot, 1 click, 1 type", text)
        self.assertIn("Total: 6 operations in 3 session(s) — claude 5, codex 1", text)
        self.assertEqual(journal.format_summary([]), "No operations recorded in this period.")


if __name__ == "__main__":
    unittest.main()
