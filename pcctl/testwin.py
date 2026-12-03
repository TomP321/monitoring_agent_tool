"""Full-screen event-logging window for the desktop selftest."""

import json
import os
import sys
import time
from importlib import import_module
from pathlib import Path
from typing import Any, cast

TEXT_H = 200
MARKS = ((100, 300, (1.0, 0.0, 0.0)), (400, 500, (0.0, 1.0, 0.0)), (700, 350, (0.0, 0.0, 1.0)))
MARK = 60


def main(argv: list[str]) -> int:
    """Run the fixture window and log its input events."""
    gi = import_module("gi")
    gi.require_version("Gtk", "4.0")
    gi.require_version("Gdk", "4.0")
    Gdk = import_module("gi.repository.Gdk")
    GLib = import_module("gi.repository.GLib")
    Gtk = import_module("gi.repository.Gtk")
    log_path, mon_x, mon_y = argv[0], int(argv[1]), int(argv[2])
    seconds = int(argv[3]) if len(argv) > 3 else 60
    spin_enabled = bool(os.environ.get("PCCTL_TESTWIN_SPIN"))
    logf = Path(log_path).open("a", buffering=1, encoding="utf-8")  # noqa: SIM115 - app callbacks own the stream until process exit

    def log(**kw: object) -> None:
        kw["t"] = round(time.time(), 3)
        logf.write(json.dumps(kw, ensure_ascii=False) + "\n")

    def on_activate(app: Any) -> None:  # noqa: ANN401 - GTK application callback
        win = Gtk.ApplicationWindow(application=app, title="pcctl selftest")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        tv = Gtk.TextView()
        tv.set_size_request(-1, TEXT_H)
        tv.set_monospace(True)
        buf = tv.get_buffer()
        buf.connect("changed", lambda b: log(ev="text", text=b.get_text(b.get_start_iter(), b.get_end_iter(), False)))  # noqa: FBT003 - GTK API
        sw = Gtk.ScrolledWindow()
        sw.set_size_request(-1, TEXT_H)
        sw.set_child(tv)
        box.append(sw)
        # Colour marks as plain CSS-coloured widgets (no pycairo dependency).
        css = Gtk.CssProvider()
        css.load_from_string(
            ".pcctl-canvas { background: rgb(38,38,38); } "
            + " ".join(
                f".pcctl-mark{i} {{ background: rgb({int(r * 255)},{int(g * 255)},{int(b * 255)}); }}"
                for i, (unused_x, unused_y, (r, g, b)) in enumerate(MARKS)
            )
        )
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )
        area = Gtk.Fixed()
        area.set_vexpand(True)
        area.add_css_class("pcctl-canvas")
        for i, (x, y, unused_rgb) in enumerate(MARKS):
            mark = Gtk.Box()
            mark.set_size_request(MARK, MARK)
            mark.add_css_class(f"pcctl-mark{i}")
            area.put(mark, x, y - TEXT_H)
        if spin_enabled:  # keep the monitor producing frames (debug aid)
            spin = Gtk.Spinner()
            spin.set_size_request(40, 40)
            spin.start()
            area.put(spin, 900, 300)
        box.append(area)
        win.set_child(box)

        kc = Gtk.EventControllerKey()
        kc.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)

        def key_pressed(controller: object, keyval: int, keycode: int, state: int) -> bool:
            log(ev="key", name=Gdk.keyval_name(keyval), state=int(state))
            return False

        kc.connect("key-pressed", key_pressed)
        win.add_controller(kc)
        gc = Gtk.GestureClick()
        gc.set_button(0)
        gc.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        gc.connect(
            "pressed",
            lambda g, n, x, y: log(
                ev="press",
                button=g.get_current_button(),
                n=n,
                x=round(x, 2),
                y=round(y, 2),
                state=int(g.get_current_event_state()),
            ),
        )
        gc.connect(
            "released",
            lambda g, n, x, y: log(ev="release", button=g.get_current_button(), x=round(x, 2), y=round(y, 2)),
        )
        win.add_controller(gc)
        sc = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.BOTH_AXES)
        sc.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)

        def scrolled(controller: Any, dx: float, dy: float) -> bool:  # noqa: ANN401 - GTK callback
            log(ev="scroll", dx=dx, dy=dy, state=int(controller.get_current_event_state()))
            return False

        sc.connect("scroll", scrolled)
        win.add_controller(sc)
        mc = Gtk.EventControllerMotion()
        mc.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        mc.connect("motion", lambda c, x, y: log(ev="motion", x=round(x, 2), y=round(y, 2)))
        mc.connect("enter", lambda c, x, y: log(ev="enter", x=round(x, 2), y=round(y, 2)))
        mc.connect("leave", lambda c: log(ev="leave"))
        win.add_controller(mc)
        win.connect("notify::is-active", lambda w, p: log(ev="active", active=w.is_active()))

        mons = Gdk.Display.get_default().get_monitors()
        target = None
        for i in range(mons.get_n_items()):
            g = mons.get_item(i).get_geometry()
            if (g.x, g.y) == (mon_x, mon_y):
                target = mons.get_item(i)
        if target is not None:
            win.fullscreen_on_monitor(target)
        else:
            win.fullscreen()
        win.present()
        tv.grab_focus()

        def ready() -> bool:
            log(
                ev="ready",
                width=win.get_width(),
                height=win.get_height(),
                scale=win.get_scale_factor(),
                text_h=TEXT_H,
                found_monitor=target is not None,
            )
            return False

        GLib.timeout_add(400, ready)

    app = Gtk.Application(application_id="local.pcctl.selftest")
    app.connect("activate", on_activate)
    GLib.timeout_add_seconds(seconds, app.quit)
    return cast(int, app.run([]))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
