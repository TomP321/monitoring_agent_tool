"""pcctl daemon: one long-lived process shared by every agent/CLI client.

It owns the Mutter session (so screenshots are instant and several agents can coexist), samples system
performance continuously, and serves newline-delimited JSON requests on a private Unix socket.
"""

import base64
import itertools
import json
import os
import signal
import socket
import socketserver
import struct
import sys
import threading
import time
import traceback
import types

import gi
from gi.repository import GLib

from . import __version__, activity, agent as agent_mod, agents as agents_mod, journal
from . import configuration as config
from .desktop import Desktop, DesktopError, gsettings
from .keys import KeyError_
from .overlay import KINDS as OVERLAY_KINDS, Overlay
from .recorder import Recorder, frames as video_frames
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
            self.settings = gsettings("org.gnome.desktop.input-sources")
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
        if (
            st
            and isinstance(st.get("layout"), dict)
            and (st["layout"].get("index") or 0) >= 0
            and st["layout"].get("index") is not None
        ):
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
                if len(kids) != want or any(
                    k is None or k.get_role_name() != "label" or not 0 < len(k.get_name() or "") <= 4 for k in kids
                ):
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
            showing = [i for i, k in enumerate(kids) if k.get_state_set().contains(Atspi.StateType.SHOWING)]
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
        self.overlay = Overlay(
            self.cfg, self.shell, log, layout=self._layout, default=lambda: self.desktop.choose(self._layout()).index
        )
        self._layout_cache = (0.0, [])
        self.keymap = Keymap(self.shell)
        self.desktop.keymap_fn = self.keymap.groups
        self.desktop.group_fn = self.keymap.current_group
        self.desktop.group_count_fn = self.keymap.source_count
        self.perf = None
        self.perf_alert_t = {}
        if perf_mod is not None:
            try:
                self.perf = perf_mod.PerfSampler(
                    interval=float(self.cfg["perf_interval_s"]), thresholds=self.cfg.get("perf_thresholds") or None
                )
                self.perf.start()
            except Exception as e:
                log(f"performance sampler failed to start: {e!r}")
        self.journal = journal.Journal(self.cfg, warn=log)
        self.tracker = agents_mod.Tracker()
        try:  # what the agents were doing before this daemon started
            recent = time.time() - 6 * 3600
            self.tracker.seed(journal.collect(lambda e: e["t"] >= recent, limit=4000, since=recent))
        except Exception:
            log(traceback.format_exc())
        self.recorder = Recorder(self.desktop, self.cfg, log, on_finish=self._recording_finished)
        self.ctx = threading.local()  # who is behind the request this thread is serving
        self.req_n = itertools.count(1)
        self.agent_cwd = {}
        self.loop = GLib.MainLoop()
        self.methods = {name[4:]: getattr(self, name) for name in dir(self) if name.startswith("rpc_")}

    # ------------------------------------------------------------------ plumbing
    def record(self, op, detail=None, t0=None, focus=None, error=None, origin=None):
        """Write one operation to the activity journal (see journal.py). Never raises. `origin` names who
        did it when that is not the request this thread is serving (something the daemon did by itself)."""
        try:
            ctx = origin if origin is not None else self.ctx
            elapsed = time.monotonic() - t0 if t0 is not None else 0.0
            started = time.time() - elapsed
            e = {"t": round(started, 3), "time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(started))}
            who, peer = getattr(ctx, "agent", None), getattr(ctx, "peer", None)
            if who is None and peer:  # a client that did not say: look at its process tree ourselves
                who = agent_mod.detect_pid(peer)
            if who:
                kind, key = str(who.get("kind") or "other")[:32], str(who.get("key") or "")[:64]
                e["agent"] = kind
                if key:
                    e["key"] = key
                    cwd = self._agent_cwd(key)
                    if cwd:
                        e["cwd"] = cwd
            if getattr(ctx, "client", None):
                e["client"] = str(ctx.client)[:120]
            if peer:
                e["pid"] = peer
            e["req"] = getattr(ctx, "req", 0)
            e["op"] = str(op)
            if detail:
                e["d"] = detail
            if t0 is not None:
                e["ms"] = round(elapsed * 1000)
            if focus:
                e["focus"] = focus
            if error is not None:
                e["err"] = str(error)[:500]
                ctx.failed = True
            self._write(e)
        except Exception:
            log(traceback.format_exc())

    def _write(self, entry):
        """One more line in the journal, and the agents' live state follows."""
        self.journal.write(entry)
        try:
            self.tracker.apply(entry)
        except Exception:
            log(traceback.format_exc())

    def _layout(self):
        """The monitors, without opening a desktop session for it (asked of Mutter at most every few seconds)."""
        if self.desktop.sess is not None:
            return self.desktop.sess["mons"]
        at, mons = self._layout_cache
        if not mons or time.monotonic() - at > 5:
            mons = self.desktop.read_layout()
            self._layout_cache = (time.monotonic(), mons)
        return mons

    def _monitors_of(self, method, params):
        """Indices of the monitors a request looks at or acts on, for the band; None when it is not tied to
        one (the keyboard, the clipboard, a window action)."""
        try:
            d, mons = self.desktop, self._layout()
            if method in ("screenshot", "record"):
                if method == "record" and params.get("action") != "start":
                    return None
                if params.get("monitor") == "all":
                    return {m.index for m in mons}
                return {d.choose(mons, params.get("monitor")).index}
            if method != "actions" or not isinstance(params.get("steps"), list):
                return None
            found = set()
            for step in params["steps"]:
                if not isinstance(step, dict) or step.get("op") not in journal.POINTER_OPS + ("move",):
                    continue
                if step.get("global") and step.get("x") is not None and step.get("y") is not None:
                    gx, gy = float(step["x"]), float(step["y"])
                    inside = [m for m in mons if m.x <= gx < m.x + m.w and m.y <= gy < m.y + m.h]
                    found.add((inside[0] if inside else d.choose(mons)).index)
                elif step.get("x") is not None or step.get("path") or step.get("monitor") is not None:
                    found.add(d.choose(mons, step.get("monitor")).index)
            return found or None
        except Exception:
            return None

    def _default_glide(self):
        try:
            return max(0, min(int(self.cfg.get("pointer_glide_ms") or 0), 5000))
        except (TypeError, ValueError):
            return 0

    def _pointer_now(self):
        """(monitor index, x, y) of the pointer as the shell sees it, or None: the user may have moved it."""
        try:
            st = self.shell.state()
            gx, gy = st["pointer"][0], st["pointer"][1]
            m, x, y = self.desktop.monitor_at(float(gx), float(gy))
            return m.index, x, y
        except Exception:
            return None

    def _agent_cwd(self, key):
        """Working directory of the agent process named by a key such as `claude:4821` (its project)."""
        if key not in self.agent_cwd:
            if len(self.agent_cwd) > 200:
                self.agent_cwd.clear()
            try:
                self.agent_cwd[key] = os.readlink(f"/proc/{int(key.rsplit(':', 1)[1])}/cwd")
            except (OSError, ValueError, IndexError):
                self.agent_cwd[key] = None
        return self.agent_cwd[key]

    def _focus(self):
        """Title and application of the focused window, or None (no shell extension, nothing focused)."""
        try:
            st = self.shell.state()
            fid = st.get("focused_window_id") if st else None
            if fid is None:
                return None
            return journal.window_brief(next((w for w in self.shell.windows() if w.get("id") == fid), None))
        except Exception:
            return None

    def handle(self, req, peer=None):
        """Serve one request and leave a trace of it in the activity journal."""
        if not isinstance(req, dict):
            return {"id": None, "error": "a request must be a JSON object"}
        params = req.get("params") if isinstance(req.get("params"), dict) else {}
        ctx = self.ctx
        ctx.agent = params.get("agent") if isinstance(params.get("agent"), dict) else None
        ctx.client, ctx.peer, ctx.req, ctx.failed = params.get("client"), peer, next(self.req_n), False
        t0 = time.monotonic()
        resp = self._dispatch(req)
        try:
            method, error = req.get("method"), resp.get("error")
            if method == "actions":  # its steps were recorded one by one as they ran
                if error is not None and not ctx.failed:
                    steps = params.get("steps")
                    self.record("actions", {"steps": len(steps) if isinstance(steps, list) else 0}, t0, error=error)
            else:
                what = journal.request_entry(
                    method, params, None if error is not None else resp.get("result"), text=self.journal.text
                )
                if what:
                    self.record(what[0], what[1], t0, focus=what[2], error=error)
        except Exception:
            log(traceback.format_exc())
        return resp

    def _dispatch(self, req):
        rid = req.get("id")
        agent = None
        try:
            fn = self.methods.get(req.get("method"))
            if fn is None:
                raise UserError(f"unknown method {req.get('method')!r}")
            params = dict(req.get("params") or {})
            agent = params.pop("agent", None)
            if agent is not None:
                try:  # show the band before the pointer moves
                    self.overlay.note(req.get("method"), agent, params, self._monitors_of(req.get("method"), params))
                except Exception:
                    log(traceback.format_exc())
            return {"id": rid, "result": fn(**params)}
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
        finally:
            if agent is not None:  # a long action must not count as silence
                self.overlay.alive(agent)

    def serve(self):
        daemon = self

        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                try:  # who is on the other end, as the kernel knows it
                    peer = struct.unpack(
                        "3i", self.request.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
                    )[0]
                except (OSError, struct.error):
                    peer = None
                for raw in self.rfile:
                    raw = raw.strip()
                    if not raw:
                        continue
                    try:
                        req = json.loads(raw)
                    except ValueError:
                        resp = {"id": None, "error": "invalid JSON"}
                    else:
                        resp = daemon.handle(req, peer)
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
                os.unlink(config.SOCKET)  # stale socket from a dead daemon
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
        GLib.timeout_add_seconds(1, self.overlay.tick)
        for sig in (signal.SIGTERM, signal.SIGINT):
            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, sig, self._quit)
        log(f"pcctl daemon {__version__} listening on {config.SOCKET}")
        try:
            self.loop.run()
        finally:
            try:
                self.recorder.stop_all("daemon exit")
            except Exception:
                log(traceback.format_exc())
            try:
                self.overlay.shutdown()
            except Exception:
                pass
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
        return {
            "version": __version__,
            "pid": os.getpid(),
            "uptime_s": int(time.time() - self.started),
            "session_open": self.desktop.is_open(),
            "monitors": self.desktop.monitors(),
            "shell_extension": ext,
            "keymap_lookup": self.keymap.display is not None,
            "layout_group": self.keymap.current_group(),
            "perf": self.perf is not None,
            "perf_error": _perf_import_error,
            "config_error": self.cfg.get("_config_error"),
            "idle_close_s": self.cfg["idle_close_s"],
            "overlay": self.overlay.status(),
            "recording": self.recorder.status()["active"],
            "journal": {
                "enabled": self.journal.enabled,
                "text": self.journal.text,
                "tools": bool(self.cfg.get("journal_tools", True)),
                "path": self.journal.path,
                "failing": self.journal.failing,
            },
        }

    def rpc_agents(self):
        """Live state of every agent on this PC (see agents.py)."""
        return self.tracker.snapshot(desktop=self.overlay.using())

    def rpc_hook(self, event, client=None, session=None, cwd=None, model=None, call=None, ops=None):
        """An agent's hook reporting what the agent does outside pcctl (see hook.py, activity.py): the
        operations go to the journal and the live state, the answer carries the performance note, if any."""
        who = getattr(self.ctx, "agent", None)
        if who and not who.get("key"):
            who = None
        ops = [o for o in ops if isinstance(o, dict) and o.get("op")][:50] if isinstance(ops, list) else []
        if event == "pre-tool":
            for o in ops[:1]:
                self.tracker.begin(who, o["op"], journal.describe(o), session=session, cwd=cwd, call=call)
            self.tracker.about(who, model=model)
            return {}
        if event in ("post-tool", "tool-failed"):
            self.tracker.finish(who, call)
        if who and self.cfg.get("journal_tools", True):
            for o in ops:
                self._write(activity.make_entry(o, who, client=client, session=session, cwd=cwd, model=model))
            self.tracker.about(who, model=model)
        if event in ("session-start", "prompt", "post-tool") and client:
            return self.perf_changes(client, force=event == "session-start")
        return {}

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

    def rpc_overlay(self, action="status", kind="claude", seconds=5, monitor=None):
        """Preview or inspect the "agent at work" band (agents drive it implicitly through their requests)."""
        ov = self.overlay
        if action == "show":
            if kind not in OVERLAY_KINDS:
                raise UserError(f"kind must be one of {', '.join(OVERLAY_KINDS)}")
            if not ov.supported():
                raise ShellUnavailable(
                    "the band needs the updated pcctl GNOME Shell extension, which loads at the next logout/login"
                )
            ov.manual(
                kind,
                seconds,
                None if monitor in (None, "", "all") else [self.desktop.choose(self._layout(), monitor).index],
            )
        elif action == "hide":
            ov.manual(None)
        elif action != "status":
            raise UserError("action must be show, hide or status")
        return ov.status()

    # ------------------------------------------------------------------ RPC: screen
    def rpc_screenshot(
        self,
        monitor=None,
        region=None,
        max_side=None,
        max_pixels=None,
        format="auto",
        scale=None,
        wait=None,
        client=None,
        encode="base64",
        path=None,
    ):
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
                out["focused"] = {
                    k: win.get(k) for k in ("id", "title", "wm_class", "monitor", "x", "y", "width", "height")
                }
        return out

    # ------------------------------------------------------------------ RPC: screen recording
    def rpc_record(
        self,
        action="status",
        monitor=None,
        fps=None,
        seconds=None,
        max_side=None,
        path=None,
        id=None,
        frames=0,
        client=None,
        format=None,
        watch=False,
    ):
        """Record a monitor to a video file: start | stop | status, and `frames` for stills out of a recording."""
        r = self.recorder
        who = getattr(self.ctx, "agent", None)
        who = {"kind": str(who.get("kind") or "other")[:32], "key": str(who.get("key") or "")[:64]} if who else None
        if action == "start":
            info = r.start(
                monitor, fps, seconds, max_side, path, who=who, client=client, format=format, watch=bool(watch)
            )
            if who and not watch:  # the band stays on for as long as the screen is being recorded
                self.overlay.pin(f"record:{info['id']}", who["kind"], info["limit_s"] + 10, [info["monitor"]])
            return info
        if action == "stop":
            info = r.stop(
                id,
                by=types.SimpleNamespace(
                    agent=who, client=client, peer=getattr(self.ctx, "peer", None), req=getattr(self.ctx, "req", 0)
                ),
                watch=bool(watch),
            )
            if frames:
                info["stills"] = self._stills(info["path"], frames, max_side)
            return info
        if action == "frames":
            return self._stills(path or r.find(id).path, frames or 6, max_side)
        if action == "status":
            return r.status()
        raise UserError("action must be start, stop, status or frames")

    def _stills(self, path, count, max_side=None):
        out = video_frames(path, int(count), int(max_side) if max_side else 1024)
        for f in out["frames"]:
            f["data"] = base64.b64encode(f["data"]).decode("ascii")
        return out

    def _recording_finished(self, rec):
        """Called by the recorder when a recording ends, however it ended."""
        self.overlay.unpin(f"record:{rec.id}")
        info = rec.info()
        detail = {
            "action": "stop",
            **{k: info[k] for k in ("id", "monitor", "path", "seconds", "frames", "bytes")},
            "reason": rec.reason,
        }
        origin = rec.stopped_by or types.SimpleNamespace(agent=rec.who, client=rec.client, peer=None, req=0)
        self.record("record", detail, error=rec.error, origin=origin)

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
            info = {}  # what the activity journal will say about this step
            focus = self._focus() if op in journal.KEYBOARD_OPS else None
            t0 = time.monotonic()
            try:
                res = {"op": op}
                if op == "move":
                    mon, x, y = self._where(step)
                    info.update(monitor=d.monitor(mon).index, x=round(x), y=round(y))
                    glide = (
                        max(0, min(int(step.get("duration_ms") or 0), 30000))
                        if step.get("smooth")
                        else self._default_glide()
                    )
                    if glide:
                        info["glide_ms"] = glide
                    d.move(
                        mon, x, y, smooth=bool(glide), duration_ms=glide, start=self._pointer_now() if glide else None
                    )
                    last_monitor = mon
                elif op == "click":
                    mon, x, y = self._where(step)
                    info.update(
                        monitor=d.monitor(mon).index,
                        x=round(x),
                        y=round(y),
                        button=step.get("button", "left"),
                        count=step.get("count", 1),
                    )
                    if step.get("mods"):
                        info["mods"] = step["mods"]
                    glide = self._default_glide()
                    if glide:  # travel there first, so that a recording shows where it went
                        info["glide_ms"] = glide
                        d.move(mon, x, y, smooth=True, duration_ms=glide, start=self._pointer_now())
                    d.click(
                        mon,
                        x,
                        y,
                        step.get("button", "left"),
                        step.get("count", 1),
                        step.get("mods"),
                        step.get("hold_ms", 40),
                    )
                    last_monitor = mon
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
                    info.update(monitor=d.monitor(mon).index, button=step.get("button", "left"))
                    if path:
                        info.update({"from": [round(v) for v in path[0]], "to": [round(v) for v in path[-1]]})
                    if step.get("mods"):
                        info["mods"] = step["mods"]
                    d.drag(mon, path, step.get("button", "left"), step.get("duration_ms", 500), step.get("mods"))
                    last_monitor = mon
                elif op == "scroll":
                    mon = x = y = None
                    info.update(dx=step.get("dx", 0), dy=step.get("dy", 0))
                    if step.get("mods"):
                        info["mods"] = step["mods"]
                    if step.get("x") is not None and step.get("y") is not None:
                        mon, x, y = self._where(step)
                        info.update(monitor=d.monitor(mon).index, x=round(x), y=round(y))
                        last_monitor = mon
                    d.scroll(mon, x, y, step.get("dx", 0), step.get("dy", 0), step.get("mods"))
                elif op == "key":
                    info.update(keys=step.get("keys") or step.get("key") or "", repeat=step.get("repeat", 1))
                    d.key(step.get("keys") or step.get("key") or "", step.get("repeat", 1), step.get("hold_ms", 0))
                elif op == "type":
                    text = step.get("text") or ""
                    info["chars"] = len(text)
                    if self.journal.text:
                        info["text"] = journal.clip(text)
                    res.update(
                        d.type_text(
                            text, step.get("delay_ms"), bool(step.get("paste")), step.get("paste_keys") or "ctrl+v"
                        )
                    )
                    if res.get("pasted"):
                        info["pasted"] = res["pasted"]
                elif op == "wait":
                    time.sleep(min(float(step.get("ms", 0)), 60_000) / 1000)
                elif op in ("keydown", "keyup"):
                    info["key"] = step.get("key") or ""
                    d.key_state(step.get("key") or "", op == "keydown")
                elif op in ("mousedown", "mouseup"):
                    info["button"] = step.get("button", "left")
                    d.button(step.get("button", "left"), op == "mousedown")
                elif op == "release_all":
                    d.release_all()
                else:
                    raise UserError(f"unknown op {op!r}")
                results.append(res)
                if op != "wait":
                    self.record(op, info, t0, focus or (self._focus() if op in journal.POINTER_OPS else None))
            except Exception as e:
                self.record(op, info, t0, focus, error=e)
                d.release_all()
                if isinstance(e, (UserError, DesktopError, KeyError_, ValueError)):
                    raise UserError(
                        f"step {i + 1} ({op}): {e}" + (f" — {i} earlier step(s) were executed" if i else "")
                    )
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
        return {"bytes": n, "held_for_s": self.cfg["clipboard_hold_s"]}

    # ------------------------------------------------------------------ RPC: windows (shell extension)
    def rpc_windows(self, action="list", id=None, match=None, x=-1, y=-1, width=-1, height=-1, state=None, client=None):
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
        elif action in (
            "minimize",
            "unminimize",
            "maximize",
            "unmaximize",
            "fullscreen",
            "unfullscreen",
            "above",
            "unabove",
        ) or action.startswith(("monitor:", "workspace:")):
            ok = sh.set_state(wid, action)
            if action in ("unmaximize", "unfullscreen") and win.get("above"):
                self._settle_window(wid)
                self._reapply_above(wid)
            elif action == "above" and (win.get("maximized") or win.get("fullscreen")):
                note = (
                    "GNOME does not keep a maximized or full-screen window above the others; the flag is "
                    "set and takes effect once the window is restored with pcctl"
                )
        elif action == "set_state" and state:
            ok = sh.set_state(wid, state)
        else:
            raise UserError(f"unknown window action {action!r}")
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
        for _ in range(2):  # verify the position really took, retry if not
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
            raise UserError(
                "performance sampler is not available" + (f" ({_perf_import_error})" if _perf_import_error else "")
            )
        return self.perf

    def rpc_perf(
        self,
        kind="snapshot",
        client=None,
        top=5,
        seconds=300,
        points=60,
        since_id=0,
        peek=False,
        force=False,
        text=True,
    ):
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
