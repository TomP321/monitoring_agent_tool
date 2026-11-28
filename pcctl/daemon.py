"""pcctl daemon: one long-lived process shared by every agent/CLI client.

It owns the Mutter session (so screenshots are instant and several agents can coexist), samples system
performance continuously, and serves newline-delimited JSON requests on a private Unix socket.
"""

import base64
import json
import os
import signal
import socket
import socketserver
import sys
import threading
import time
import traceback

import gi
from gi.repository import Gio, GLib

from . import __version__, config
from .desktop import Desktop, DesktopError
from .keys import KeyError_
from .shell import Shell, ShellUnavailable

try:
    from . import perf as perf_mod
except Exception as _e:  # the tool must keep working without the performance module
    perf_mod = None
    _perf_import_error = repr(_e)
else:
    _perf_import_error = None


class UserError(Exception):
    """Caller mistake: reported as a plain message, no traceback."""


def log(msg):
    sys.stderr.write(f"{time.strftime('%H:%M:%S')} {msg}\n")
    sys.stderr.flush()


class Keymap:
    """Which layout groups can produce a keysym (via GDK, on the main loop) and which group is active."""

    def __init__(self, shell):
        self.shell = shell
        self.display = None
        self.cache = {}
        self.cache_t = 0.0
        self.atspi, self.atspi_group, self.atspi_t = None, None, -10.0
        self.main_thread = threading.get_ident()
        try:
            gi.require_version("Gtk", "4.0")
            gi.require_version("Gdk", "4.0")
            from gi.repository import Gdk, Gtk
            if Gtk.init_check():
                self.display = Gdk.Display.get_default()
        except Exception as e:
            log(f"keymap lookup unavailable ({e}); assuming a Latin layout")
        try:
            self.settings = Gio.Settings.new("org.gnome.desktop.input-sources")
        except Exception:
            self.settings = None

    def _on_main(self, fn, timeout=1.0):
        if threading.get_ident() == self.main_thread:
            return fn()
        box, done = [], threading.Event()

        def run():
            try:
                box.append(fn())
            except Exception as e:
                box.append(e)
            done.set()
            return False

        GLib.idle_add(run)
        if not done.wait(timeout) or isinstance(box[0], Exception):
            return None
        return box[0]

    def groups(self, keysym):
        if self.display is None:
            return None
        now = time.monotonic()
        if now - self.cache_t > 5:
            self.cache, self.cache_t = {}, now
        if keysym not in self.cache:
            def look():
                ok, keys = self.display.map_keyval(keysym)
                return {k.group for k in keys} if ok and keys else set()
            res = self._on_main(look)
            if res is None:
                return None
            self.cache[keysym] = res
        return self.cache[keysym]

    def source_count(self):
        try:
            return max(1, min(3, len(self.settings.get_value("sources").unpack())))
        except Exception:
            return 1

    def current_group(self):
        """Index of the active keyboard layout, or None when it cannot be determined."""
        st = self.shell.state(max_age=1.0)
        if st and isinstance(st.get("layout"), dict) and (st["layout"].get("index") or 0) >= 0 \
                and st["layout"].get("index") is not None:
            return int(st["layout"]["index"]) % 3
        if self.source_count() == 1:
            return 0
        now = time.monotonic()
        if now - self.atspi_t > 1.5:
            self.atspi_group = self._on_main(self._atspi_group, timeout=2.0)
            self.atspi_t = now
        return self.atspi_group

    def _atspi_group(self):
        """Without the shell extension: read the panel's keyboard indicator through the accessibility tree.
        The indicator holds one label per input source, in order; the visible one is the active layout."""
        try:
            if self.atspi is None:
                gi.require_version("Atspi", "2.0")
                from gi.repository import Atspi
                Atspi.init()
                self.atspi = Atspi
            Atspi = self.atspi
            desktop = Atspi.get_desktop(0)
            shell = None
            for i in range(desktop.get_child_count()):
                app = desktop.get_child_at_index(i)
                if app is not None and app.get_name() == "gnome-shell":
                    shell = app
                    break
            if shell is None:
                return None
            want = len(self.settings.get_value("sources").unpack())

            def labels_of(menu):
                if menu.get_child_count() != 1:
                    return None
                box = menu.get_child_at_index(0)
                kids = [box.get_child_at_index(i) for i in range(box.get_child_count())]
                if len(kids) != want or any(k is None or k.get_role_name() != "label"
                                            or not 0 < len(k.get_name() or "") <= 4 for k in kids):
                    return None
                return kids

            def find(node, depth):
                if depth > 8:
                    return None
                for i in range(node.get_child_count()):
                    c = node.get_child_at_index(i)
                    if c is None:
                        continue
                    if c.get_role_name() == "menu":
                        kids = labels_of(c)
                        if kids:
                            return kids
                    r = find(c, depth + 1)
                    if r:
                        return r
                return None

            kids = find(shell, 0)
            if not kids:
                return None
            showing = [i for i, k in enumerate(kids)
                       if k.get_state_set().contains(Atspi.StateType.SHOWING)]
            return showing[0] % 3 if len(showing) == 1 else None
        except Exception:
            return None


class Daemon:
    def __init__(self):
        self.cfg = config.load()
        self.started = time.time()
        os.makedirs(config.RUNTIME_DIR, mode=0o700, exist_ok=True)
        os.makedirs(config.STATE_DIR, mode=0o700, exist_ok=True)
        self.desktop = Desktop(self.cfg, log)
        self.shell = Shell(self.desktop.bus)
        self.keymap = Keymap(self.shell)
        self.desktop.keymap_fn = self.keymap.groups
        self.desktop.group_fn = self.keymap.current_group
        self.desktop.group_count_fn = self.keymap.source_count
        self.perf = None
        self.perf_alert_t = {}
        if perf_mod is not None:
            try:
                self.perf = perf_mod.PerfSampler(interval=float(self.cfg["perf_interval_s"]),
                                                 thresholds=self.cfg.get("perf_thresholds") or None)
                self.perf.start()
            except Exception as e:
                log(f"performance sampler failed to start: {e!r}")
        self.audit_lock = threading.Lock()
        self.loop = GLib.MainLoop()
        self.methods = {name[4:]: getattr(self, name) for name in dir(self) if name.startswith("rpc_")}

    # ------------------------------------------------------------------ plumbing
    def audit(self, client, what):
        path = os.path.join(config.STATE_DIR, "actions.log")
        line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} [{client or '?'}] {what}\n"
        with self.audit_lock:
            try:
                if os.path.exists(path) and os.path.getsize(path) > 2_000_000:
                    os.replace(path, path + ".1")
                with open(path, "a", encoding="utf-8") as f:
                    f.write(line)
            except OSError:
                pass

    def handle(self, req):
        rid = req.get("id")
        try:
            fn = self.methods.get(req.get("method"))
            if fn is None:
                raise UserError(f"unknown method {req.get('method')!r}")
            return {"id": rid, "result": fn(**(req.get("params") or {}))}
        except (UserError, DesktopError, KeyError_, ShellUnavailable, ValueError) as e:
            return {"id": rid, "error": str(e)}
        except TypeError as e:
            if "rpc_" in str(e) or "argument" in str(e):
                return {"id": rid, "error": f"bad parameters: {e}"}
            log(traceback.format_exc())
            return {"id": rid, "error": f"internal error: {e!r}"}
        except GLib.Error as e:
            log(traceback.format_exc())
            return {"id": rid, "error": f"desktop call failed: {e.message}"}
        except Exception as e:
            log(traceback.format_exc())
            return {"id": rid, "error": f"internal error: {e!r}"}

    def serve(self):
        daemon = self

        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                for raw in self.rfile:
                    raw = raw.strip()
                    if not raw:
                        continue
                    try:
                        req = json.loads(raw)
                    except ValueError:
                        resp = {"id": None, "error": "invalid JSON"}
                    else:
                        resp = daemon.handle(req)
                    try:
                        self.wfile.write(json.dumps(resp, ensure_ascii=False).encode() + b"\n")
                        self.wfile.flush()
                    except OSError:
                        return

        class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
            daemon_threads = True
            allow_reuse_address = True

        if os.path.exists(config.SOCKET):
            probe = socket.socket(socket.AF_UNIX)
            try:
                probe.settimeout(0.5)
                probe.connect(config.SOCKET)
            except OSError:
                os.unlink(config.SOCKET)        # stale socket from a dead daemon
            else:
                probe.close()
                log("another pcctl daemon is already running; exiting")
                return 0
        old = os.umask(0o177)
        try:
            server = Server(config.SOCKET, Handler)
        finally:
            os.umask(old)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        GLib.timeout_add_seconds(10, self._tick)
        for sig in (signal.SIGTERM, signal.SIGINT):
            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, sig, self._quit)
        log(f"pcctl daemon {__version__} listening on {config.SOCKET}")
        try:
            self.loop.run()
        finally:
            try:
                self.desktop.close("daemon exit")
            finally:
                try:
                    os.unlink(config.SOCKET)
                except OSError:
                    pass
        return 0

    def _tick(self):
        try:
            self.desktop.idle_check()
        except Exception:
            log(traceback.format_exc())
        return True

    def _quit(self):
        self.loop.quit()
        return False

    # ------------------------------------------------------------------ RPC: status
    def rpc_ping(self):
        return {"ok": True, "version": __version__, "pid": os.getpid()}

    def rpc_status(self):
        ext = self.shell.available(max_age=5)
        return {"version": __version__, "pid": os.getpid(), "uptime_s": int(time.time() - self.started),
                "session_open": self.desktop.is_open(), "monitors": self.desktop.monitors(),
                "shell_extension": ext, "keymap_lookup": self.keymap.display is not None,
                "layout_group": self.keymap.current_group(),
                "perf": self.perf is not None, "perf_error": _perf_import_error,
                "config_error": self.cfg.get("_config_error"),
                "idle_close_s": self.cfg["idle_close_s"]}

    def rpc_monitors(self):
        return self.desktop.monitors()

    def rpc_session(self, action="status"):
        if action == "open":
            self.desktop.ensure_open()
        elif action == "close":
            self.desktop.close("requested")
        elif action == "release":
            self.desktop.release_all()
        elif action != "status":
            raise UserError("action must be open, close, release or status")
        return {"session_open": self.desktop.is_open()}

    def rpc_shutdown(self):
        GLib.idle_add(self._quit)
        return {"ok": True}

    # ------------------------------------------------------------------ RPC: screen
    def rpc_screenshot(self, monitor=None, region=None, max_side=None, max_pixels=None, format="auto",
                       scale=None, wait=None, client=None, encode="base64", path=None):
        shot = self.desktop.screenshot(monitor, region, max_side, max_pixels, format, scale, wait)
        data = shot.pop("data")
        shot["bytes"] = len(data)
        if path:
            with open(path, "wb") as f:
                f.write(data)
            shot["path"] = path
        elif encode == "base64":
            shot["data"] = base64.b64encode(data).decode("ascii")
        shot["monitors"] = self.desktop.monitors()
        st = self.shell.state(max_age=0.3)
        if st:
            shot["shell"] = self._brief_shell(st)
        return shot

    def _brief_shell(self, st):
        out = {"pointer": st.get("pointer"), "overview": st.get("overview"), "locked": st.get("locked")}
        fid = st.get("focused_window_id")
        if fid is not None:
            try:
                win = next((w for w in self.shell.windows() if w.get("id") == fid), None)
            except Exception:
                win = None
            if win:
                out["focused"] = {k: win.get(k) for k in ("id", "title", "wm_class", "monitor", "x", "y",
                                                           "width", "height")}
        return out

    # ------------------------------------------------------------------ RPC: input
    def _where(self, step):
        """Resolve a step's target to (monitor index, x, y) in that monitor's pixels."""
        if step.get("x") is None or step.get("y") is None:
            raise UserError(f"{step.get('op')}: x and y are required")
        if step.get("global"):
            m, x, y = self.desktop.monitor_at(float(step["x"]), float(step["y"]))
            return m.index, x, y
        return step.get("monitor"), float(step["x"]), float(step["y"])

    def rpc_actions(self, steps, client=None):
        """Run input steps in order. Coordinates are pixels of `monitor` (default 0) unless `global` is set."""
        if not isinstance(steps, list) or not steps:
            raise UserError("steps must be a non-empty list")
        d = self.desktop
        results = []
        last_monitor = None
        for i, step in enumerate(steps):
            op = step.get("op")
            try:
                res = {"op": op}
                if op == "move":
                    mon, x, y = self._where(step)
                    d.move(mon, x, y, smooth=bool(step.get("smooth")), duration_ms=step.get("duration_ms", 150))
                    last_monitor = mon
                    self.audit(client, f"move m{mon or 0} {x:.0f},{y:.0f}")
                elif op == "click":
                    mon, x, y = self._where(step)
                    d.click(mon, x, y, step.get("button", "left"), step.get("count", 1), step.get("mods"),
                            step.get("hold_ms", 40))
                    last_monitor = mon
                    self.audit(client, f"click {step.get('button', 'left')} x{step.get('count', 1)} "
                                       f"m{mon or 0} {x:.0f},{y:.0f} mods={step.get('mods') or ''}")
                elif op == "drag":
                    pts = step.get("path") or []
                    path, mon = [], step.get("monitor")
                    for p in pts:
                        if step.get("global"):
                            m, px, py = d.monitor_at(float(p[0]), float(p[1]))
                            mon = m.index
                            path.append((px, py))
                        else:
                            path.append((float(p[0]), float(p[1])))
                    d.drag(mon, path, step.get("button", "left"), step.get("duration_ms", 500), step.get("mods"))
                    last_monitor = mon
                    self.audit(client, f"drag m{mon or 0} {path[0]} -> {path[-1]}")
                elif op == "scroll":
                    mon = x = y = None
                    if step.get("x") is not None and step.get("y") is not None:
                        mon, x, y = self._where(step)
                        last_monitor = mon
                    d.scroll(mon, x, y, step.get("dx", 0), step.get("dy", 0), step.get("mods"))
                    self.audit(client, f"scroll dx={step.get('dx', 0)} dy={step.get('dy', 0)}")
                elif op == "key":
                    d.key(step.get("keys") or step.get("key") or "", step.get("repeat", 1), step.get("hold_ms", 0))
                    self.audit(client, f"key {step.get('keys') or step.get('key')} x{step.get('repeat', 1)}")
                elif op == "type":
                    text = step.get("text") or ""
                    res.update(d.type_text(text, step.get("delay_ms"), bool(step.get("paste")),
                                           step.get("paste_keys") or "ctrl+v"))
                    self.audit(client, f"type {len(text)} chars")
                elif op == "wait":
                    time.sleep(min(float(step.get("ms", 0)), 60_000) / 1000)
                elif op in ("keydown", "keyup"):
                    d.key_state(step.get("key") or "", op == "keydown")
                    self.audit(client, f"{op} {step.get('key')}")
                elif op in ("mousedown", "mouseup"):
                    d.button(step.get("button", "left"), op == "mousedown")
                    self.audit(client, f"{op} {step.get('button', 'left')}")
                elif op == "release_all":
                    d.release_all()
                else:
                    raise UserError(f"unknown op {op!r}")
                results.append(res)
            except Exception as e:
                d.release_all()
                if isinstance(e, (UserError, DesktopError, KeyError_, ValueError)):
                    raise UserError(f"step {i + 1} ({op}): {e}" + (f" — {i} earlier step(s) were executed" if i else ""))
                raise
        return {"done": len(results), "results": results, "monitor": last_monitor}

    # ------------------------------------------------------------------ RPC: clipboard
    def rpc_clipboard_get(self, client=None):
        got = self.desktop.clipboard_get()
        if "image" in got:
            got["image"] = base64.b64encode(got["image"]).decode("ascii")
        return got

    def rpc_clipboard_set(self, text, client=None):
        n = self.desktop.clipboard_set(str(text))
        self.audit(client, f"clipboard set {n} bytes")
        return {"bytes": n, "held_for_s": self.cfg["clipboard_hold_s"]}

    # ------------------------------------------------------------------ RPC: windows (shell extension)
    def rpc_windows(self, action="list", id=None, match=None, x=-1, y=-1, width=-1, height=-1, state=None,
                    client=None):
        sh = self.shell
        if action == "list":
            return {"windows": sh.windows(), "state": sh.state()}
        if action == "state":
            st = sh.state()
            if st is None:
                raise ShellUnavailable(__import__("pcctl.shell", fromlist=["HINT"]).HINT)
            return st
        win = sh.find(id, match)
        wid = win["id"]
        note = None
        if action in ("focus", "activate"):
            ok = sh.activate(wid)
        elif action == "close":
            ok = sh.close(wid)
        elif action in ("move", "resize", "move_resize"):
            ok = self._move_window(win, x, y, width, height)
        elif action in ("minimize", "unminimize", "maximize", "unmaximize", "fullscreen", "unfullscreen",
                        "above", "unabove") or action.startswith(("monitor:", "workspace:")):
            ok = sh.set_state(wid, action)
            if action in ("unmaximize", "unfullscreen") and win.get("above"):
                self._settle_window(wid)
                self._reapply_above(wid)
            elif action == "above" and (win.get("maximized") or win.get("fullscreen")):
                note = ("GNOME does not keep a maximized or full-screen window above the others; the flag is "
                        "set and takes effect once the window is restored with pcctl")
        elif action == "set_state" and state:
            ok = sh.set_state(wid, state)
        else:
            raise UserError(f"unknown window action {action!r}")
        self.audit(client, f"window {action} {wid} {win.get('title')!r}")
        time.sleep(0.15)
        after = next((w for w in sh.windows() if w.get("id") == wid), None)
        return {"ok": bool(ok), "window": after or win, "note": note}

    def _window(self, wid):
        return next((w for w in self.shell.windows() if w.get("id") == wid), None)

    def _settle_window(self, wid, timeout=1.5):
        """Wait until a window has left the maximized/full-screen state (the client resizes asynchronously)."""
        deadline = time.monotonic() + timeout
        w = self._window(wid)
        while w and (w.get("maximized") or w.get("fullscreen")) and time.monotonic() < deadline:
            time.sleep(0.05)
            w = self._window(wid)
        time.sleep(0.12)
        return w

    def _reapply_above(self, wid):
        # Mutter computes the "always on top" layer when the flag is set and skips maximized windows;
        # toggling the flag after the window was restored makes it effective.
        self.shell.set_state(wid, "unabove")
        self.shell.set_state(wid, "above")

    def _move_window(self, win, x, y, width, height):
        """Move/resize, first restoring a maximized or full-screen window and waiting for that to finish:
        otherwise the compositor applies the new size but puts the window back at its saved position."""
        sh, wid = self.shell, win["id"]
        was_special = win.get("fullscreen") or win.get("maximized")
        if win.get("fullscreen"):
            sh.set_state(wid, "unfullscreen")
        if win.get("maximized"):
            sh.set_state(wid, "unmaximize")
        if was_special:
            self._settle_window(wid)
        ok = sh.move_resize(wid, x, y, width, height)
        for _ in range(2):                       # verify the position really took, retry if not
            time.sleep(0.2)
            w = self._window(wid)
            if not w or all(want == -1 or w.get(key) == want for key, want in (("x", x), ("y", y))):
                break
            ok = sh.move_resize(wid, x, y, width, height)
        if was_special and win.get("above"):
            self._reapply_above(wid)
        return ok

    # ------------------------------------------------------------------ RPC: performance
    def _need_perf(self):
        if self.perf is None:
            raise UserError("performance sampler is not available" +
                            (f" ({_perf_import_error})" if _perf_import_error else ""))
        return self.perf

    def rpc_perf(self, kind="snapshot", client=None, top=5, seconds=300, points=60, since_id=0, peek=False,
                 force=False, text=True):
        p = self._need_perf()
        if kind == "snapshot":
            snap = p.snapshot(top=int(top))
            return {"snapshot": snap, "text": perf_mod.format_snapshot(snap, top=min(int(top), 5)) if text else None}
        if kind == "history":
            return p.history(seconds=int(seconds), points=int(points))
        if kind == "events":
            return {"events": p.events(since_id=int(since_id))}
        if kind == "changes":
            return self.perf_changes(client or "anon", peek=peek, force=force)
        raise UserError("kind must be snapshot, history, events or changes")

    def perf_changes(self, client, peek=False, force=False):
        """Substantial change since this client's last report (rate-limited), as {'text': ...} or {}."""
        p = self.perf
        if p is None:
            return {}
        now = time.monotonic()
        last = self.perf_alert_t.get(client, 0)
        if not force and now - last < float(self.cfg["perf_alert_min_interval_s"]):
            return {}
        ch = p.changes(client, peek=peek, force=force)
        if not ch:
            return {}
        if not peek:
            if len(self.perf_alert_t) > 500:
                self.perf_alert_t.clear()
            self.perf_alert_t[client] = now
        if force and not ch.get("items"):
            return {"text": perf_mod.format_snapshot(ch["snapshot"]), "changes": ch}
        return {"text": perf_mod.format_changes(ch), "changes": ch}


def main():
    d = Daemon()
    return d.serve()
