from __future__ import annotations

import contextlib
import os
import shutil
import signal
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from types import FrameType

from .config import Config
from .graphics import Graphics
from .services import RestartAction, Service, restart_action
from .settings import Settings


def bus_has(name: str) -> bool:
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
    trace: bool
    system_bus: bool
    recorder: bool
    usage: bool

    @classmethod
    def detect(cls, config: Config) -> Availability:
        return cls(
            os.access("/run/sandbox", os.W_OK) and shutil.which("sandbox-exectrace") is not None,
            bool(config.system_bus_conf)
            and Path(config.system_bus_conf).exists()
            and not Path("/run/systemd/system").exists(),
            config.desktop and shutil.which("sandbox-recorder") is not None,
            shutil.which("sandbox-usage") is not None,
        )


class Session(Settings, Graphics):
    def service_table(self, available: Availability) -> list[Service]:
        def sock(name: str) -> Callable[[], bool]:
            return lambda: (Path(self.config.runtime) / name).exists()

        services = []
        if available.trace:
            # first of all: from here on every program that starts in the container is written down
            services.append(
                Service(self, "exectrace", ["sandbox-exectrace"], ready=lambda: Path("/run/sandbox/exec.sock").exists())
            )
        if available.system_bus:
            services.append(
                Service(
                    self,
                    "system-bus",
                    [
                        "dbus-daemon",
                        f"--config-file={self.config.system_bus_conf}",
                        "--nofork",
                        "--nopidfile",
                        f"--address=unix:path={self.config.system_bus_socket}",
                    ],
                    ready=lambda: Path(self.config.system_bus_socket).exists(),
                )
            )
        services.append(
            Service(
                self,
                "dbus",
                ["dbus-daemon", "--session", "--nofork", "--nopidfile", f"--address={self.config.bus}"],
                ready=sock("bus"),
                vital=True,
                after_start=self.apply_settings,
            )
        )
        if not self.config.desktop:
            services.append(
                Service(self, "pcctld", [self.config.pcctl, "daemon"], ready=sock(str(Path("pcctl") / "daemon.sock")))
            )
        else:
            services += [
                Service(self, "pipewire", ["pipewire"], ready=sock("pipewire-0")),
                Service(self, "wireplumber", ["wireplumber", "-p", "sandbox"]),
                Service(
                    self,
                    "gnome-shell",
                    ["gnome-shell", "--headless", "--wayland", "--virtual-monitor", self.config.resolution],
                    ready=lambda: (
                        (Path(self.config.runtime) / "wayland-0").exists()
                        and bus_has("org.gnome.Mutter.RemoteDesktop")
                        and bus_has("org.gnome.Mutter.ScreenCast")
                    ),
                    ready_timeout=120,
                    on_line=self.x_display,
                    after_start=self.x_authority,
                ),
                Service(
                    self,
                    "pcctld",
                    [self.config.pcctl, "daemon"],
                    ready=sock(str(Path("pcctl") / "daemon.sock")),
                    after_start=self.settle_desktop,
                ),
            ]
        if self.config.desktop and available.recorder:
            services.append(Service(self, "recorder", ["sandbox-recorder"]))
        if available.usage:
            services.append(Service(self, "usage", ["sandbox-usage"]))
        if self.config.listen:
            services.append(Service(self, "mcp", [self.config.pcctl, "mcp", "--http", self.config.listen]))

        return services

    def supervise(self, services: list[Service]) -> int:
        code = 0
        while not self.stopping.wait(1.0):
            for s in services:
                alive = s.alive()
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
                        self.say(f"{s.name} died (status {status}): the session cannot go on", s.name)
                        code = 1
                        self.stopping.set()
                        break
                    case RestartAction.RESTART:
                        status = s.proc.returncode if s.proc else "n/a"
                        self.say(f"died (status {status}), restarting", s.name)
                        s.pause = min(s.pause * 2, 30.0)
                        s.start()
        for s in reversed(services):
            s.stop()
        self.say("stopped")
        return code

    def main(self) -> int:
        Path(self.config.log_dir).mkdir(exist_ok=True, parents=True)
        try:
            Path(self.config.runtime).mkdir(mode=0o700, exist_ok=True, parents=True)
        except OSError as e:
            self.say(f"cannot create {self.config.runtime}: {e}")
            return 1
        if not self.config.desktop:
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
                self.session_env.pop(k, None)
            self.session_env["PCCTL_HEADLESS"] = "1"
            self.session_env["QT_QPA_PLATFORM"] = "offscreen"  # a Qt program (FreeCAD) without a display
        os.environ.update(self.session_env)
        self.attach_accounts()
        self.write_env_file()
        self.describe_graphics()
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
            with contextlib.suppress(OSError):  # left over when the container was killed: the next start would fail
                (Path(self.config.runtime) / stale).unlink()
        for lock in ("/tmp/.X0-lock", "/tmp/.X11-unix/X0"):
            try:
                if Path(lock).stat().st_uid == os.getuid():
                    Path(lock).unlink()
            except OSError:
                pass

        available = Availability.detect(self.config)
        if available.system_bus:
            with contextlib.suppress(OSError):
                Path(self.config.system_bus_socket).unlink()
        else:
            os.environ.pop("DBUS_SYSTEM_BUS_ADDRESS", None)
            self.session_env.pop("DBUS_SYSTEM_BUS_ADDRESS", None)
            self.write_env_file()
        services = self.service_table(available)

        def on_signal(signum: int, _frame: FrameType | None) -> None:
            self.say(f"signal {signal.Signals(signum).name}: stopping")
            self.stopping.set()

        signal.signal(signal.SIGTERM, on_signal)
        signal.signal(signal.SIGINT, on_signal)

        self.say(
            f"starting the desktop session: monitor {self.config.resolution}, runtime {self.config.runtime}"
            if self.config.desktop
            else f"starting the session without a desktop (headless image): runtime {self.config.runtime}"
        )
        for s in services:
            if self.stopping.is_set():
                break
            if not s.start() and s.vital:
                self.say(f"{s.name} is required and did not start: giving up")
                self.stopping.set()
        if not self.stopping.is_set():
            self.say("ready" + (f": MCP on http://{self.config.listen}/mcp" if self.config.listen else ""))

        return self.supervise(services)


def main() -> int:
    return Session(Config.from_env()).main()
