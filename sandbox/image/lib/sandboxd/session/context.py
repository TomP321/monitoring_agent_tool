import sys
import threading
import time
from collections.abc import Callable

from .config import Config


class Context:
    def __init__(self, config: Config) -> None:
        self.config = config
        self.out_lock = threading.Lock()
        self.stopping = threading.Event()
        self.attached_env: dict[str, str] = {}
        self.session_env: dict[str, str] = {
            "XDG_RUNTIME_DIR": config.runtime,
            "DBUS_SESSION_BUS_ADDRESS": config.bus,
            "DBUS_SYSTEM_BUS_ADDRESS": f"unix:path={config.system_bus_socket}",
            "XDG_SESSION_TYPE": "wayland",
            "XDG_CURRENT_DESKTOP": "GNOME",
            "XDG_SESSION_DESKTOP": "gnome",
            "WAYLAND_DISPLAY": "wayland-0",
            "DISPLAY": ":0",
            "MOZ_ENABLE_WAYLAND": "1",
            "QT_QPA_PLATFORM": "wayland;xcb",
            "NO_AT_BRIDGE": "1",
            "PCCTL_SANDBOX": "1",
        }

    def say(self, msg: str, name: str = "session") -> None:
        with self.out_lock:
            sys.stdout.write(f"{time.strftime('%H:%M:%S')} [{name}] {msg}\n")
            sys.stdout.flush()

    def wait_for(self, test: Callable[[], bool], timeout: float, step: float = 0.1) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and not self.stopping.is_set():
            if test():
                return True
            time.sleep(step)
        return False
