"""Daemon state and compatibility RPC methods."""

from __future__ import annotations

import itertools
import time
import traceback
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from importlib import import_module
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from .. import agents as agents_mod
from .. import configuration as config
from .. import journal
from ..configuration import Configuration
from ..desktop import Desktop, Monitor
from ..desktop.models import Pointer, Selector
from ..overlay import Overlay
from ..recorder import Recorder, Recording
from ..shell import Shell
from . import actions, geometry, journal_records, screens, status, telemetry, transport, windows
from .keymap import Keymap
from .models import RequestContext, Wire, log

if TYPE_CHECKING:
    from ..perf import PerfSampler


@dataclass(init=False)
class Daemon:
    """State shared by the Unix socket requests and GLib loop."""

    settings: Configuration
    cfg: Mapping[str, Any]
    started: float
    desktop: Desktop
    shell: Shell
    overlay: Overlay
    layout_cache: tuple[float, list[Monitor]]
    keymap: Keymap
    perf: PerfSampler | None
    perf_import_error: str | None
    perf_alert_t: dict[str, float]
    journal: journal.Journal
    tracker: agents_mod.Tracker
    recorder: Recorder
    ctx: RequestContext
    req_n: Iterator[int]
    agent_cwd: dict[str, str | None]
    loop: Any
    methods: dict[str, Callable[..., object]]

    def __init__(self, settings: Configuration | None = None) -> None:
        GLib = import_module("gi.repository.GLib")
        self.settings = settings or config.load()
        self.cfg = cast(Mapping[str, Any], self.settings)
        self.started = time.time()
        self.settings.runtime_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
        self.settings.state_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
        self.desktop = Desktop(self.cfg, log)
        self.shell = Shell(self.desktop.bus)
        self.overlay = Overlay(
            self.cfg, self.shell, log, layout=self.layout, default=lambda: self.desktop.choose(self.layout()).index
        )
        self.layout_cache = (0.0, [])
        self.keymap = Keymap(self.shell)
        self.desktop.keymap_fn = self.keymap.groups
        self.desktop.group_fn = self.keymap.current_group
        self.desktop.group_count_fn = self.keymap.source_count
        self.perf = None
        self.perf_alert_t = {}
        self.perf_import_error = None
        try:
            from .. import perf as perf_mod
        except Exception as error:
            self.perf_import_error = repr(error)
        else:
            try:
                self.perf = perf_mod.PerfSampler(
                    interval=float(self.cfg["perf_interval_s"]), thresholds=self.cfg.get("perf_thresholds") or None
                )
                self.perf.start()
            except Exception as e:
                log(f"performance sampler failed to start: {e!r}")
        self.journal = journal.Journal(self.cfg, warn=log)
        self.tracker = agents_mod.Tracker()
        try:
            recent = time.time() - 6 * 3600
            self.tracker.seed(journal.collect(lambda e: e["t"] >= recent, limit=4000, since=recent))
        except Exception:
            log(traceback.format_exc())
        self.recorder = Recorder(self.desktop, self.cfg, log, on_finish=self.recording_finished)
        self.ctx = RequestContext()
        self.req_n = itertools.count(1)
        self.agent_cwd = {}
        self.loop = GLib.MainLoop()
        self.methods = {name[4:]: getattr(self, name) for name in dir(self) if name.startswith("rpc_")}

    def record(
        self,
        op: object,
        detail: Wire | None = None,
        t0: float | None = None,
        focus: Wire | None = None,
        error: object = None,
        origin: object = None,
    ) -> None:
        """Write one operation using its request context."""
        journal_records.record(self, op, detail, t0, focus, error, origin)

    def write_entry(self, entry: Wire) -> None:
        """Append the journal entry and update the tracker."""
        journal_records.write_entry(self, entry)

    def cwd_for(self, key: str) -> str | None:
        """Cache the working directory of the identified agent process."""
        return journal_records.cwd_for(self, key)

    def focus(self) -> Wire | None:
        """Return the focused window description, if known."""
        return journal_records.focus(self)

    def layout(self) -> list[Monitor]:
        """Read or reuse the current monitor geometry."""
        return geometry.layout(self)

    def monitors_of(self, method: str, params: Wire) -> set[int] | None:
        """Identify the monitors used by one request."""
        return geometry.monitors_of(self, method, params)

    def default_glide(self) -> int:
        """Read the bounded configured pointer glide duration."""
        return geometry.default_glide(self)

    def pointer_now(self) -> Pointer | None:
        """Resolve the current pointer position from shell state."""
        return geometry.pointer_now(self)

    def where(self, step: Wire) -> tuple[Selector, float, float]:
        """Resolve one action target to monitor pixel coordinates."""
        return geometry.where(self, step)

    def handle(self, req: object, peer: int | None = None) -> Wire:
        """Handle a request and journal its result."""
        return transport.handle(self, req, peer)

    def dispatch(self, req: Wire) -> Wire:
        """Dispatch a JSON request and retain its error response format."""
        return transport.dispatch(self, req)

    def serve(self) -> int:
        """Run the private Unix socket server and desktop loop."""
        return transport.serve(self)

    def tick(self) -> bool:
        """Check the desktop session for idleness."""
        return transport.tick(self)

    def quit_loop(self) -> bool:
        """Stop the GLib event loop."""
        return transport.quit_loop(self)

    def rpc_ping(self) -> Wire:
        """Return the daemon version and process ID."""
        return status.rpc_ping(self)

    def rpc_status(self) -> Wire:
        """Report session, extension and service status."""
        return status.rpc_status(self)

    def rpc_agents(self) -> Wire:
        """Return the live agent snapshot."""
        return status.rpc_agents(self)

    def rpc_hook(
        self,
        event: str,
        client: str | None = None,
        session: str | None = None,
        cwd: str | None = None,
        model: str | None = None,
        call: object = None,
        ops: object = None,
    ) -> Wire:
        """Apply an agent hook event and return a performance note."""
        return status.rpc_hook(self, event, client, session, cwd, model, call, ops)

    def rpc_monitors(self) -> list[Wire]:
        """List the available monitors."""
        return status.rpc_monitors(self)

    def rpc_session(self, action: str = "status") -> Wire:
        """Open, close, release or inspect the session."""
        return status.rpc_session(self, action)

    def rpc_shutdown(self) -> Wire:
        """Schedule daemon shutdown on the main loop."""
        return status.rpc_shutdown(self)

    def rpc_overlay(
        self, action: str = "status", kind: str = "claude", seconds: float = 5, monitor: Selector = None
    ) -> Wire:
        """Preview or report the agent band."""
        return status.rpc_overlay(self, action, kind, seconds, monitor)

    def rpc_screenshot(
        self,
        monitor: Selector = None,
        region: list[float] | None = None,
        max_side: int | None = None,
        max_pixels: int | None = None,
        format: str = "auto",
        scale: float | None = None,
        wait: Wire | None = None,
        client: str | None = None,
        encode: str = "base64",
        path: str | None = None,
    ) -> Wire:
        """Return screenshot metadata and encoded image or file path."""
        return screens.rpc_screenshot(
            self, monitor, region, max_side, max_pixels, format, scale, wait, client, encode, path
        )

    def brief_shell(self, st: Wire) -> Wire:
        """Return the compact pointer and focused-window description."""
        return screens.brief_shell(self, st)

    def rpc_record(
        self,
        action: str = "status",
        monitor: Selector = None,
        fps: int | None = None,
        seconds: float | None = None,
        max_side: int | None = None,
        path: str | None = None,
        id: str | None = None,
        frames: int = 0,
        client: str | None = None,
        format: str | None = None,
        *,
        watch: bool = False,
    ) -> Wire:
        """Start, stop, inspect or decode a recording."""
        return screens.rpc_record(
            self, action, monitor, fps, seconds, max_side, path, id, frames, client, format, watch=watch
        )

    def stills(self, path: str | Path, count: int, max_side: int | None = None) -> Wire:
        """Encode decoded video frames for the JSON response."""
        return screens.stills(self, path, count, max_side)

    def recording_finished(self, rec: Recording) -> None:
        """Unpin the band and journal recording completion."""
        screens.recording_finished(self, rec)

    def rpc_clipboard_get(self, client: str | None = None) -> Wire:
        """Return clipboard content with images encoded in base64."""
        return screens.rpc_clipboard_get(self, client)

    def rpc_clipboard_set(self, text: object, client: str | None = None) -> Wire:
        """Set text and report its byte count and hold interval."""
        return screens.rpc_clipboard_set(self, text, client)

    def rpc_actions(self, steps: list[Wire], client: str | None = None) -> Wire:
        """Execute input steps in order and journal each result."""
        return actions.rpc_actions(self, steps, client)

    def rpc_windows(
        self,
        action: str = "list",
        id: int | str | None = None,
        match: str | None = None,
        x: int = -1,
        y: int = -1,
        width: int = -1,
        height: int = -1,
        state: str | None = None,
        client: str | None = None,
    ) -> Wire:
        """List, move or change a shell window."""
        return windows.rpc_windows(self, action, id, match, x, y, width, height, state, client)

    def window(self, wid: int | str) -> Wire | None:
        """Find a currently visible shell window by ID."""
        return windows.window(self, wid)

    def settle_window(self, wid: int | str, timeout: float = 1.5) -> Wire | None:
        """Wait until a window leaves fullscreen or maximized state."""
        return windows.settle_window(self, wid, timeout)

    def reapply_above(self, wid: int | str) -> None:
        """Reapply the above-window flag after restoring a window."""
        windows.reapply_above(self, wid)

    def move_window(self, win: Wire, x: int, y: int, width: int, height: int) -> object:
        """Restore, move and verify the requested window geometry."""
        return windows.move_window(self, win, x, y, width, height)

    def need_perf(self) -> PerfSampler:
        """Return the sampler or report why it is unavailable."""
        return telemetry.need_perf(self)

    def rpc_perf(
        self,
        kind: str = "snapshot",
        client: str | None = None,
        top: int = 5,
        seconds: int = 300,
        points: int = 60,
        since_id: int = 0,
        *,
        peek: bool = False,
        force: bool = False,
        text: bool = True,
    ) -> Wire:
        """Dispatch snapshot, history, event and change requests."""
        return telemetry.rpc_perf(self, kind, client, top, seconds, points, since_id, peek=peek, force=force, text=text)

    def perf_changes(self, client: str, *, peek: bool = False, force: bool = False) -> Wire:
        """Return a rate-limited client performance note."""
        return telemetry.perf_changes(self, client, peek=peek, force=force)
