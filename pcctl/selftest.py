"""End-to-end test using a temporary full-screen event window."""

import base64
import contextlib
import json
import os
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from importlib import import_module
from pathlib import Path
from typing import Any, cast

from . import configuration as config
from . import testwin
from .client import Client

type Wire = dict[str, Any]


@dataclass
class Log:
    """Read position in the event window's log."""

    path: Path
    pos: int = 0


def read_events(log: Log) -> list[Wire]:
    """Read complete event lines since the last read."""
    with log.path.open(encoding="utf-8") as stream:
        stream.seek(log.pos)
        data = stream.read()
        log.pos = stream.tell()
    return [json.loads(line) for line in data.splitlines() if line.strip()]


def wait_events(log: Log, pred: Callable[[list[Wire]], bool], timeout: float = 2.0) -> list[Wire]:
    """Collect event lines until the predicate is true or time runs out."""
    got: list[Wire] = []
    deadline = time.monotonic() + timeout
    while True:
        got += read_events(log)
        if pred(got) or time.monotonic() > deadline:
            return got
        time.sleep(0.03)


def request(client: Client, method: str, **params: object) -> Any:  # noqa: ANN401 - daemon JSON boundary
    """Read the fixture's daemon response."""
    return client.call(method, **params)


def main(monitor: int | None = None) -> int:
    """Run the live selftest and print its checks."""
    import subprocess

    settings = config.load()
    c = Client("selftest")
    mons = request(c, "monitors")
    if monitor is None:
        monitor = len(mons) - 1  # prefer a secondary monitor: less in the user's way
    mon = mons[monitor]
    scale = cast(float, mon["scale"])
    tmp = tempfile.mkdtemp(prefix="pcctl-selftest-")
    log_path = Path(tmp) / "events.jsonl"
    log_path.open("w").close()
    proc = subprocess.Popen(
        [sys.executable, "-m", "pcctl.testwin", str(log_path), str(mon["x"]), str(mon["y"]), "90"],
        cwd=settings.root,
        stderr=subprocess.DEVNULL,
    )
    log = Log(log_path)
    results: list[bool] = []

    def check(name: str, ok: bool, detail: str = "") -> None:  # noqa: FBT001 - local assertion helper
        results.append(ok)
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))

    def act(*steps: Wire) -> Wire:
        return cast(
            Wire,
            request(
                c,
                "actions",
                steps=[
                    dict(s, monitor=monitor) if s["op"] in ("click", "move", "drag", "scroll") else s for s in steps
                ],
            ),
        )

    try:
        ev = wait_events(log, lambda e: any(x["ev"] == "ready" for x in e), 8)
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

        def to_px(value: float) -> float:
            return value * scale

        gi = import_module("gi")
        gi.require_version("GdkPixbuf", "2.0")
        GdkPixbuf = import_module("gi.repository.GdkPixbuf")
        Gio = import_module("gi.repository.Gio")
        GLib = import_module("gi.repository.GLib")

        t0 = time.monotonic()
        shot = request(
            c, "screenshot", monitor=monitor, max_side=0, max_pixels=0, format="png", wait={"settle_ms": 300}
        )
        dt = time.monotonic() - t0
        pb = GdkPixbuf.Pixbuf.new_from_stream(
            Gio.MemoryInputStream.new_from_bytes(GLib.Bytes.new(base64.b64decode(shot["data"]))), None
        )
        px, n, stride = pb.get_pixels(), pb.get_n_channels(), pb.get_rowstride()
        ok, seen = True, []
        for mx, my, rgb in testwin.MARKS:
            cx, cy = int(to_px(mx + testwin.MARK / 2)), int(to_px(my + testwin.MARK / 2))
            o = cy * stride + cx * n
            pixel_color = tuple(px[o + i] for i in range(3))
            want = tuple(int(v * 255) for v in rgb)
            seen.append(pixel_color)
            ok = ok and all(abs(a - b) <= 40 for a, b in zip(pixel_color, want, strict=False))
        check(
            "screenshot shows the right pixels at the right place",
            ok and (shot["width"], shot["height"]) == (mon["width"], mon["height"]),
            f"{shot['width']}x{shot['height']} in {dt * 1000:.0f} ms, marks {seen}",
        )
        small = request(c, "screenshot", monitor=monitor)
        check(
            "downscaled screenshot fits model limits",
            max(small["width"], small["height"]) <= 1568 and small["width"] * small["height"] <= 1_160_000,
            f"{small['width']}x{small['height']}, {small['bytes'] // 1024} KiB {small['mime']}",
        )

        read_events(log)
        pts = [(150, 320), (mon["width"] / scale - 40, 260), (640.5, 480.25), (60, mon["height"] / scale - 30)]
        hits = []
        for x, y in pts:
            act({"op": "click", "x": to_px(x), "y": to_px(y)})
            ev = wait_events(log, lambda e: any(v["ev"] == "release" for v in e))
            p = next((v for v in ev if v["ev"] == "press"), None)
            hits.append(p is not None and abs(p["x"] - x) <= 1 and abs(p["y"] - y) <= 1 and p["button"] == 1)
            if not hits[-1]:
                print(f"      click at ({x}, {y}) -> {[v for v in ev if v['ev'] != 'motion']}")
        check("left click lands on the requested pixel", all(hits), f"{sum(hits)}/{len(hits)} points")

        act({"op": "click", "x": to_px(300), "y": to_px(400), "count": 2})
        ev = wait_events(log, lambda e: sum(v["ev"] == "release" for v in e) >= 2)
        check(
            "double click",
            any(v["ev"] == "press" and v.get("n") == 2 for v in ev),
            str([(v["ev"], v.get("n")) for v in ev if v["ev"] in ("press", "release")]),
        )

        act(
            {"op": "click", "x": to_px(310), "y": to_px(410), "button": "right"},
            {"op": "click", "x": to_px(320), "y": to_px(420), "button": "middle"},
        )
        ev = wait_events(log, lambda e: sum(v["ev"] == "release" for v in e) >= 2)
        check("right and middle buttons", [v["button"] for v in ev if v["ev"] == "press"] == [3, 2])

        act({"op": "click", "x": to_px(330), "y": to_px(430), "mods": "ctrl+shift"})
        ev = wait_events(log, lambda e: any(v["ev"] == "release" for v in e))
        p = next((v for v in ev if v["ev"] == "press"), {})
        check("click with modifiers held", p.get("state", 0) & 0x5 == 0x5, f"state=0x{p.get('state', 0):x}")
        wait_events(log, lambda e: False, 0.15)

        act({"op": "drag", "path": [[to_px(200), to_px(600)], [to_px(520), to_px(700)]], "duration_ms": 300})
        ev = wait_events(log, lambda e: any(v["ev"] == "release" for v in e), 3)
        pr = next((v for v in ev if v["ev"] == "press"), None)
        rl = next((v for v in ev if v["ev"] == "release"), None)
        moves = [v for v in ev if v["ev"] == "motion"]
        check(
            "drag (press, intermediate motion, release)",
            bool(pr)
            and bool(rl)
            and pr is not None
            and rl is not None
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
        ev = wait_events(log, lambda e: sum(v["ev"] == "scroll" for v in e) >= 7)
        sc = [(v["dx"], v["dy"]) for v in ev if v["ev"] == "scroll"]
        check(
            "scroll wheel (down 3, up 2, right 2)",
            sum(dy for unused_dx, dy in sc) == 1 and sum(dx for dx, unused_dy in sc) == 2 and len(sc) == 7,
            str(sc),
        )

        def text_after(steps: list[Wire], expect: str, timeout: float = 3.0) -> tuple[str | None, list[Wire]]:
            read_events(log)
            act(*steps)
            ev = wait_events(log, lambda e: any(v["ev"] == "text" and v["text"] == expect for v in e), timeout)
            texts = [v["text"] for v in ev if v["ev"] == "text"]
            return (texts[-1] if texts else None), ev

        act({"op": "click", "x": to_px(300), "y": to_px(80)})
        sample = "Ciao è à ò ù {~} [@#] €5 `x` W\tfine"
        got, unused_events = text_after([{"op": "type", "text": sample}], sample)
        check("typing in the active layout (accents, AltGr symbols, tab)", got == sample, repr(got))

        got, unused_events = text_after([{"op": "key", "keys": "ctrl+a BackSpace"}], "")
        check("shortcut sequence ctrl+a, BackSpace", got == "", repr(got))

        got, unused_events = text_after([{"op": "type", "text": "riga1\nriga2"}], "riga1\nriga2")
        check("newline presses Enter", got == "riga1\nriga2", repr(got))
        text_after([{"op": "key", "keys": "ctrl+a Delete"}], "")

        uni = "emoji 😀 → ✓ 日本"
        read_events(log)
        r = act({"op": "type", "text": uni})
        ev = wait_events(log, lambda e: any(v["ev"] == "text" and v["text"] == uni for v in e), 4)
        got = ([v["text"] for v in ev if v["ev"] == "text"] or [None])[-1]
        check(
            "characters outside the layout go through the clipboard",
            got == uni,
            f"{got!r}, pasted={r['results'][0].get('pasted')}",
        )

        token = f"pcctl-clip-{os.getpid()}"
        request(c, "clipboard_set", text=token)
        check("clipboard set then get", request(c, "clipboard_get").get("text") == token)
        got, unused_events = text_after([{"op": "key", "keys": "ctrl+a ctrl+v"}], token)
        check("application pastes what pcctl put on the clipboard", got == token, repr(got))
        text_after([{"op": "key", "keys": "ctrl+a Delete"}], "")
        text_after([{"op": "type", "text": "copiato dall'app"}], "copiato dall'app")
        act({"op": "key", "keys": "ctrl+a ctrl+c"})
        got = None
        for unused_attempt in range(20):
            time.sleep(0.1)
            got = request(c, "clipboard_get").get("text")
            if got == "copiato dall'app":
                break
        check("pcctl reads what the application copied", got == "copiato dall'app", repr(got))

        t0 = time.monotonic()
        act({"op": "click", "x": to_px(500), "y": to_px(500)})
        request(c, "screenshot", monitor=monitor, wait={})
        check("action + settled screenshot round trip", ok=True, detail=f"{(time.monotonic() - t0) * 1000:.0f} ms")

        try:
            p = request(c, "perf", kind="snapshot")
            check(
                "performance snapshot",
                bool(p["snapshot"].get("cpu")) and bool(p["snapshot"].get("mem")),
                p["text"].splitlines()[0],
            )
        except Exception as e:
            check("performance snapshot", ok=False, detail=str(e))
    finally:
        proc.terminate()
        try:
            proc.wait(3)
        except subprocess.TimeoutExpired:
            proc.kill()
        with contextlib.suppress(Exception):
            request(c, "session", action="release")
    bad = results.count(False)
    print(f"{len(results) - bad}/{len(results)} checks passed" + ("" if not bad else f", {bad} FAILED"))
    return 1 if bad else 0
