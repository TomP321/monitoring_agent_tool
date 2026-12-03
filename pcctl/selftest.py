"""`pcctl selftest`: drive a temporary full-screen window and verify every capability end to end.

It takes over one monitor, the mouse and the keyboard for a few seconds. Nothing outside the test window is
touched (clicks and keys land in the window; the clipboard is overwritten with test strings).
"""

import base64
import json
import os
import subprocess
import sys
import tempfile
import time

from . import testwin
from . import configuration as config
from .client import Client


class Log:
    def __init__(self, path):
        self.path, self.pos = path, 0

    def read(self):
        with open(self.path, encoding="utf-8") as f:
            f.seek(self.pos)
            data = f.read()
            self.pos = f.tell()
        return [json.loads(line) for line in data.splitlines() if line.strip()]

    def wait(self, pred, timeout=2.0):
        """Collect events until pred(events) is true or the timeout expires."""
        got, deadline = [], time.monotonic() + timeout
        while True:
            got += self.read()
            if pred(got) or time.monotonic() > deadline:
                return got
            time.sleep(0.03)


def main(monitor=None):
    c = Client("selftest")
    mons = c.call("monitors")
    if monitor is None:
        monitor = len(mons) - 1  # prefer a secondary monitor: less in the user's way
    mon = mons[monitor]
    scale = mon["scale"]
    tmp = tempfile.mkdtemp(prefix="pcctl-selftest-")
    log_path = os.path.join(tmp, "events.jsonl")
    open(log_path, "w").close()
    proc = subprocess.Popen(
        [sys.executable, "-m", "pcctl.testwin", log_path, str(mon["x"]), str(mon["y"]), "90"],
        cwd=config.ROOT,
        stderr=subprocess.DEVNULL,
    )
    log = Log(log_path)
    results = []

    def check(name, ok, detail=""):
        results.append(ok)
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))

    def act(*steps):
        return c.call(
            "actions",
            steps=[dict(s, monitor=monitor) if s["op"] in ("click", "move", "drag", "scroll") else s for s in steps],
        )

    try:
        ev = log.wait(lambda e: any(x["ev"] == "ready" for x in e), 8)
        ready = next((x for x in ev if x["ev"] == "ready"), None)
        if not ready:
            print("selftest: the test window did not appear")
            return 2
        print(f"pcctl selftest on monitor {monitor} ({mon['connector']} {mon['width']}x{mon['height']}, scale {scale})")
        full = abs(ready["width"] * scale - mon["width"]) <= 2
        check(
            "test window covers the monitor",
            full and ready["found_monitor"],
            f"window {ready['width']}x{ready['height']} logical",
        )
        to_px = lambda v: v * scale  # noqa: E731  window (logical) coordinate -> monitor pixel

        # --- screenshot: colour marks must be exactly where the window drew them
        import gi

        gi.require_version("GdkPixbuf", "2.0")
        from gi.repository import GdkPixbuf, Gio, GLib

        t0 = time.monotonic()
        shot = c.call("screenshot", monitor=monitor, max_side=0, max_pixels=0, format="png", wait={"settle_ms": 300})
        dt = time.monotonic() - t0
        pb = GdkPixbuf.Pixbuf.new_from_stream(
            Gio.MemoryInputStream.new_from_bytes(GLib.Bytes.new(base64.b64decode(shot["data"]))), None
        )
        px, n, stride = pb.get_pixels(), pb.get_n_channels(), pb.get_rowstride()
        ok, seen = True, []
        for mx, my, rgb in testwin.MARKS:
            cx, cy = int(to_px(mx + testwin.MARK / 2)), int(to_px(my + testwin.MARK / 2))
            o = cy * stride + cx * n
            got = tuple(px[o + i] for i in range(3))
            want = tuple(int(v * 255) for v in rgb)
            seen.append(got)
            ok = ok and all(abs(a - b) <= 40 for a, b in zip(got, want))
        check(
            "screenshot shows the right pixels at the right place",
            ok and (shot["width"], shot["height"]) == (mon["width"], mon["height"]),
            f"{shot['width']}x{shot['height']} in {dt * 1000:.0f} ms, marks {seen}",
        )
        small = c.call("screenshot", monitor=monitor)
        check(
            "downscaled screenshot fits model limits",
            max(small["width"], small["height"]) <= 1568 and small["width"] * small["height"] <= 1_160_000,
            f"{small['width']}x{small['height']}, {small['bytes'] // 1024} KiB {small['mime']}",
        )

        # --- pointer
        log.read()
        pts = [(150, 320), (mon["width"] / scale - 40, 260), (640.5, 480.25), (60, mon["height"] / scale - 30)]
        hits = []
        for x, y in pts:
            act({"op": "click", "x": to_px(x), "y": to_px(y)})
            ev = log.wait(lambda e: any(v["ev"] == "release" for v in e))
            p = next((v for v in ev if v["ev"] == "press"), None)
            hits.append(p is not None and abs(p["x"] - x) <= 1 and abs(p["y"] - y) <= 1 and p["button"] == 1)
            if not hits[-1]:
                print(f"      click at ({x}, {y}) -> {[v for v in ev if v['ev'] != 'motion']}")
        check("left click lands on the requested pixel", all(hits), f"{sum(hits)}/{len(hits)} points")

        act({"op": "click", "x": to_px(300), "y": to_px(400), "count": 2})
        ev = log.wait(lambda e: sum(v["ev"] == "release" for v in e) >= 2)
        check(
            "double click",
            any(v["ev"] == "press" and v.get("n") == 2 for v in ev),
            str([(v["ev"], v.get("n")) for v in ev if v["ev"] in ("press", "release")]),
        )

        act(
            {"op": "click", "x": to_px(310), "y": to_px(410), "button": "right"},
            {"op": "click", "x": to_px(320), "y": to_px(420), "button": "middle"},
        )
        ev = log.wait(lambda e: sum(v["ev"] == "release" for v in e) >= 2)
        check("right and middle buttons", [v["button"] for v in ev if v["ev"] == "press"] == [3, 2])

        act({"op": "click", "x": to_px(330), "y": to_px(430), "mods": "ctrl+shift"})
        ev = log.wait(lambda e: any(v["ev"] == "release" for v in e))
        p = next((v for v in ev if v["ev"] == "press"), {})
        check("click with modifiers held", p.get("state", 0) & 0x5 == 0x5, f"state=0x{p.get('state', 0):x}")
        log.wait(lambda e: False, 0.15)

        act({"op": "drag", "path": [[to_px(200), to_px(600)], [to_px(520), to_px(700)]], "duration_ms": 300})
        ev = log.wait(lambda e: any(v["ev"] == "release" for v in e), 3)
        pr = next((v for v in ev if v["ev"] == "press"), None)
        rl = next((v for v in ev if v["ev"] == "release"), None)
        moves = [v for v in ev if v["ev"] == "motion"]
        check(
            "drag (press, intermediate motion, release)",
            bool(pr and rl)
            and abs(pr["x"] - 200) <= 1
            and abs(rl["x"] - 520) <= 1
            and abs(rl["y"] - 700) <= 1
            and len(moves) >= 5,
            f"{len(moves)} motion events",
        )

        act(
            {"op": "scroll", "x": to_px(400), "y": to_px(450), "dy": 3},
            {"op": "scroll", "dy": -2},
            {"op": "scroll", "dx": 2},
        )
        ev = log.wait(lambda e: sum(v["ev"] == "scroll" for v in e) >= 7)
        sc = [(v["dx"], v["dy"]) for v in ev if v["ev"] == "scroll"]
        check(
            "scroll wheel (down 3, up 2, right 2)",
            sum(dy for _dx, dy in sc) == 1 and sum(dx for dx, _dy in sc) == 2 and len(sc) == 7,
            str(sc),
        )

        # --- keyboard
        def text_after(steps, expect, timeout=3.0):
            log.read()
            act(*steps)
            ev = log.wait(lambda e: any(v["ev"] == "text" and v["text"] == expect for v in e), timeout)
            texts = [v["text"] for v in ev if v["ev"] == "text"]
            return (texts[-1] if texts else None), ev

        act({"op": "click", "x": to_px(300), "y": to_px(80)})
        sample = "Ciao è à ò ù {~} [@#] €5 `x` W\tfine"
        got, _ = text_after([{"op": "type", "text": sample}], sample)
        check("typing in the active layout (accents, AltGr symbols, tab)", got == sample, repr(got))

        got, _ = text_after([{"op": "key", "keys": "ctrl+a BackSpace"}], "")
        check("shortcut sequence ctrl+a, BackSpace", got == "", repr(got))

        got, _ = text_after([{"op": "type", "text": "riga1\nriga2"}], "riga1\nriga2")
        check("newline presses Enter", got == "riga1\nriga2", repr(got))
        text_after([{"op": "key", "keys": "ctrl+a Delete"}], "")

        uni = "emoji 😀 → ✓ 日本"
        log.read()
        r = act({"op": "type", "text": uni})
        ev = log.wait(lambda e: any(v["ev"] == "text" and v["text"] == uni for v in e), 4)
        got = ([v["text"] for v in ev if v["ev"] == "text"] or [None])[-1]
        check(
            "characters outside the layout go through the clipboard",
            got == uni,
            f"{got!r}, pasted={r['results'][0].get('pasted')}",
        )

        # --- clipboard
        token = f"pcctl-clip-{os.getpid()}"
        c.call("clipboard_set", text=token)
        check("clipboard set then get", c.call("clipboard_get").get("text") == token)
        got, _ = text_after([{"op": "key", "keys": "ctrl+a ctrl+v"}], token)
        check("application pastes what pcctl put on the clipboard", got == token, repr(got))
        text_after([{"op": "key", "keys": "ctrl+a Delete"}], "")
        text_after([{"op": "type", "text": "copiato dall'app"}], "copiato dall'app")
        act({"op": "key", "keys": "ctrl+a ctrl+c"})
        got = None
        for _ in range(20):
            time.sleep(0.1)
            got = c.call("clipboard_get").get("text")
            if got == "copiato dall'app":
                break
        check("pcctl reads what the application copied", got == "copiato dall'app", repr(got))

        # --- feedback loop timing
        t0 = time.monotonic()
        act({"op": "click", "x": to_px(500), "y": to_px(500)})
        c.call("screenshot", monitor=monitor, wait={})
        check("action + settled screenshot round trip", True, f"{(time.monotonic() - t0) * 1000:.0f} ms")

        try:
            p = c.call("perf", kind="snapshot")
            check(
                "performance snapshot",
                bool(p["snapshot"].get("cpu")) and bool(p["snapshot"].get("mem")),
                p["text"].splitlines()[0],
            )
        except Exception as e:
            check("performance snapshot", False, str(e))
    finally:
        proc.terminate()
        try:
            proc.wait(3)
        except subprocess.TimeoutExpired:
            proc.kill()
        try:
            c.call("session", action="release")
        except Exception:
            pass
    bad = results.count(False)
    print(f"{len(results) - bad}/{len(results)} checks passed" + ("" if not bad else f", {bad} FAILED"))
    return 1 if bad else 0
