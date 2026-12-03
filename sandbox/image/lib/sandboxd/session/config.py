from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class Config:
    # Keep externally supplied paths as spelled: some are logged, passed to the
    # environment, or checked as literal prefixes. File operations use Path.
    home: str
    runtime: str
    resolution: str
    listen: str
    pcctl: str
    accounts: str
    log_dir: str
    desktop: bool
    env_file: str
    bus: str
    system_bus_conf: str
    system_bus_socket: str

    config_home: str
    pointer_glide_ms: str
    task_window: str

    @classmethod
    def from_env(cls) -> Config:
        env = dict(os.environ)
        home = str(Path("~").expanduser())
        runtime = env.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
        resolution = env.get("SANDBOX_RESOLUTION") or "1920x1080"
        listen = env.get("SANDBOX_MCP_LISTEN", "0.0.0.0:8765")
        pcctl = env.get("SANDBOX_PCCTL") or "pcctl"
        accounts = env.get("SANDBOX_ACCOUNTS", "sandbox-accounts")
        log_dir = env.get("SANDBOX_LOG_DIR") or str(Path(home) / ".local" / "state" / "sandbox" / "logs")
        desktop = (env.get("SANDBOX_DESKTOP") or "1").strip().lower() not in (
            "0",
            "false",
            "no",
            "off",
        ) and shutil.which("gnome-shell") is not None
        env_file = str(Path(runtime) / "sandbox.env")
        bus = f"unix:path={runtime}/bus"
        system_bus_conf = env.get("SANDBOX_SYSTEM_BUS_CONF", "/etc/sandbox/system-bus.conf")
        system_bus_socket = (
            "/run/dbus/system_bus_socket"
            if os.access("/run/dbus", os.W_OK)
            else str(Path(runtime) / "system_bus_socket")
        )
        return cls(
            home=home,
            runtime=runtime,
            resolution=resolution,
            listen=listen,
            pcctl=pcctl,
            accounts=accounts,
            log_dir=log_dir,
            desktop=desktop,
            env_file=env_file,
            bus=bus,
            system_bus_conf=system_bus_conf,
            system_bus_socket=system_bus_socket,
            config_home=env.get("XDG_CONFIG_HOME") or str(Path(home) / ".config"),
            pointer_glide_ms=env.get("SANDBOX_POINTER_GLIDE_MS") or "300",
            task_window=(env.get("SANDBOX_TASK_WINDOW") or "maximized").lower(),
        )
