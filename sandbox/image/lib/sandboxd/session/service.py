"""Program service loop."""

from __future__ import annotations

import contextlib
import os
import shutil
import signal
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from types import FrameType

from .configuration import Config
from .context import Session, say
from .graphics import describe_graphics
from .services import RestartAction, Service, restart_action, service_alive, start_service, stop_service
from .settings import apply_settings, attach_accounts, settle_desktop, write_env_file, x_authority, x_display


def bus_has(name: str) -> bool:
    """Check whether a bus name has an owner."""
    r = subprocess.run(
        [
            "gdbus",
            "call",
            "--session",
            "--dest",
            "org.freedesktop.DBus",
            "--object-path",
            "/org/freedesktop/DBus",
            "--method",
            "org.freedesktop.DBus.NameHasOwner",
            name,
        ],
        capture_output=True,
        text=True,
        timeout=10,
    )
    return r.returncode == 0 and "true" in r.stdout


@dataclass(frozen=True, slots=True)
class Availability:
    """Optional services available in the image."""

    trace: bool
    system_bus: bool
    recorder: bool
    usage: bool

    @classmethod
    def detect(cls, config: Config) -> Availability:
        """Detect available optional services."""
        return cls(
            os.access("/run/sandbox", os.W_OK) and shutil.which("sandbox-exectrace") is not None,
            bool(config.system_bus_conf)
            and Path(config.system_bus_conf).exists()
            and not Path("/run/systemd/system").exists(),
            config.desktop and shutil.which("sandbox-recorder") is not None,
            shutil.which("sandbox-usage") is not None,
        )


def service_table(state: Session, available: Availability) -> list[Service]:
    """Construct the ordered service table."""

    def sock(name: str) -> Callable[[], bool]:
        """Build a socket readiness predicate."""
        return lambda: (Path(state.config.runtime) / name).exists()

    services = []
    if available.trace:
        services.append(
            Service(state, "exectrace", ["sandbox-exectrace"], ready=lambda: Path("/run/sandbox/exec.sock").exists())
        )
    if available.system_bus:
        services.append(
            Service(
                state,
                "system-bus",
                [
                    "dbus-daemon",
                    f"--config-file={state.config.system_bus_conf}",
                    "--nofork",
                    "--nopidfile",
                    f"--address=unix:path={state.config.system_bus_socket}",
                ],
                ready=lambda: Path(state.config.system_bus_socket).exists(),
            )
        )
    services.append(
        Service(
            state,
            "dbus",
            ["dbus-daemon", "--session", "--nofork", "--nopidfile", f"--address={state.config.bus}"],
            ready=sock("bus"),
            vital=True,
            after_start=partial(apply_settings, state),
        )
    )
    if not state.config.desktop:
        services.append(
            Service(state, "pcctld", [state.config.pcctl, "daemon"], ready=sock(str(Path("pcctl") / "daemon.sock")))
        )
    else:
        services += [
            Service(state, "pipewire", ["pipewire"], ready=sock("pipewire-0")),
            Service(state, "wireplumber", ["wireplumber", "-p", "sandbox"]),
            Service(
                state,
                "gnome-shell",
                ["gnome-shell", "--headless", "--wayland", "--virtual-monitor", state.config.resolution],
                ready=lambda: (
                    (Path(state.config.runtime) / "wayland-0").exists()
                    and bus_has("org.gnome.Mutter.RemoteDesktop")
                    and bus_has("org.gnome.Mutter.ScreenCast")
                ),
                ready_timeout=120,
                on_line=partial(x_display, state),
                after_start=partial(x_authority, state),
            ),
            Service(
                state,
                "pcctld",
                [state.config.pcctl, "daemon"],
                ready=sock(str(Path("pcctl") / "daemon.sock")),
                after_start=partial(settle_desktop, state),
            ),
        ]
    if state.config.desktop and available.recorder:
        services.append(Service(state, "recorder", ["sandbox-recorder"]))
    if available.usage:
        services.append(Service(state, "usage", ["sandbox-usage"]))
    if state.config.listen:
        services.append(Service(state, "mcp", [state.config.pcctl, "mcp", "--http", state.config.listen]))

    return services


def supervise(state: Session, services: list[Service], code: int = 0) -> int:
    """Supervise child processes until shutdown."""
    while not state.stopping.wait(1.0):
        for s in services:
            alive = service_alive(s)
            action = restart_action(
                alive=alive,
                vital=s.vital,
                elapsed=time.monotonic() - s.last_start if alive or not s.vital else 0,
                pause=s.pause,
            )
            match action:
                case RestartAction.KEEP | RestartAction.WAIT:
                    continue
                case RestartAction.RESET:
                    s.pause = 1.0
                    continue
                case RestartAction.EXIT:
                    status = s.proc.returncode if s.proc else "n/a"
                    say(state, f"{s.name} died (status {status}): the session cannot go on", s.name)
                    code = status if isinstance(status, int) else 1
                    state.stopping.set()
                    break
                case RestartAction.RESTART:
                    status = s.proc.returncode if s.proc else "n/a"
                    say(state, f"died (status {status}), restarting", s.name)
                    s.pause = min(s.pause * 2, 30.0)
                    start_service(s)
    for s in reversed(services):
        stop_service(s)
    say(state, "stopped")
    return code


def serve(state: Session) -> int:
    """Run the service with the supplied state."""
    Path(state.config.log_dir).mkdir(exist_ok=True, parents=True)
    try:
        Path(state.config.runtime).mkdir(mode=0o700, exist_ok=True, parents=True)
    except OSError as e:
        say(state, f"cannot create {state.config.runtime}: {e}")
        return 1
    if not state.config.desktop:
        for k in (
            "XDG_SESSION_TYPE",
            "XDG_CURRENT_DESKTOP",
            "XDG_SESSION_DESKTOP",
            "WAYLAND_DISPLAY",
            "DISPLAY",
            "MOZ_ENABLE_WAYLAND",
            "QT_QPA_PLATFORM",
            "NO_AT_BRIDGE",
        ):
            state.session_env.pop(k, None)
        state.session_env["PCCTL_HEADLESS"] = "1"
        state.session_env["QT_QPA_PLATFORM"] = "offscreen"
    os.environ.update(state.session_env)
    attach_accounts(state)
    write_env_file(state)
    describe_graphics(state)
    for stale in (
        "bus",
        "wayland-0",
        "wayland-0.lock",
        "pipewire-0",
        "pipewire-0.lock",
        "pipewire-0-manager",
        "pipewire-0-manager.lock",
        str(Path("pcctl") / "daemon.sock"),
    ):
        with contextlib.suppress(OSError):
            (Path(state.config.runtime) / stale).unlink()
    for lock in ("/tmp/.X0-lock", "/tmp/.X11-unix/X0"):
        try:
            if Path(lock).stat().st_uid == os.getuid():
                Path(lock).unlink()
        except OSError:
            pass

    available = Availability.detect(state.config)
    if available.system_bus:
        with contextlib.suppress(OSError):
            Path(state.config.system_bus_socket).unlink()
    else:
        os.environ.pop("DBUS_SYSTEM_BUS_ADDRESS", None)
        state.session_env.pop("DBUS_SYSTEM_BUS_ADDRESS", None)
        write_env_file(state)
    services = service_table(state, available)

    def on_signal(signum: int, unused_frame: FrameType | None) -> None:
        """Request orderly shutdown."""
        say(state, f"signal {signal.Signals(signum).name}: stopping")
        state.stopping.set()

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)

    say(
        state,
        f"starting the desktop session: monitor {state.config.resolution}, runtime {state.config.runtime}"
        if state.config.desktop
        else f"starting the session without a desktop (headless image): runtime {state.config.runtime}",
    )
    code = 0
    for s in services:
        if state.stopping.is_set():
            break
        if not start_service(s) and s.vital:
            say(state, f"{s.name} is required and did not start: giving up")
            status = s.proc.returncode if s.proc else None
            code = status if status is not None else 1
            state.stopping.set()
    if not state.stopping.is_set():
        say(state, "ready" + (f": MCP on http://{state.config.listen}/mcp" if state.config.listen else ""))

    return supervise(state, services, code)


def main() -> int:
    """Run the command."""
    return serve(Session(Config.from_env()))
