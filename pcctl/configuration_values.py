"""Lightweight path and user-settings reader for the hook hot path."""

import json
import os


def join_path(*parts: str) -> str:
    """Join textual paths without importing pathlib on every hook."""
    return os.path.join(*parts)  # noqa: PTH118


def path_values() -> dict[str, str]:
    """Resolve the standard pcctl paths from the current environment."""
    home = os.path.expanduser("~")  # noqa: PTH111 - avoid pathlib on the hook path

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # noqa: PTH100, PTH120
    runtime = join_path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}", "pcctl")
    state = join_path(os.environ.get("XDG_STATE_HOME") or join_path(home, ".local", "state"), "pcctl")
    config = join_path(os.environ.get("XDG_CONFIG_HOME") or join_path(home, ".config"), "pcctl", "config.json")
    return {
        "HOME": home,
        "ROOT": root,
        "BIN": join_path(root, "bin", "pcctl"),
        "RUNTIME_DIR": runtime,
        "SOCKET": join_path(runtime, "daemon.sock"),
        "STATE_DIR": state,
        "CONFIG_FILE": config,
    }


def __getattr__(name: str) -> str:
    if name not in ("HOME", "ROOT", "BIN", "RUNTIME_DIR", "SOCKET", "STATE_DIR", "CONFIG_FILE"):
        raise AttributeError(name)
    try:
        return path_values()[name]
    except KeyError:
        raise AttributeError(name) from None


def defaults() -> dict[str, object]:
    """Create the default user configuration."""
    return {
        "max_side": 1568,
        "max_pixels": 1_150_000,
        "png_max_bytes": 900_000,
        "jpeg_quality": 88,
        "settle_ms": 250,
        "quiet_ms": 180,
        "stable_max_ms": 1800,
        "idle_close_s": 180,
        "clipboard_hold_s": 900,
        "capture_fps": 30,
        "disable_animations": False,
        "key_delay_ms": 6,
        "pointer_glide_ms": 0,
        "task_window": False,
        "task_window_linger_s": 20,
        "task_window_font_pt": 13,
        "task_cast": False,
        "perf_interval_s": 2.0,
        "perf_alert_min_interval_s": 20,
        "perf_thresholds": {},
        "feedback_screenshot": True,
        "default_monitor": 1,
        "overlay": True,
        "overlay_hold_s": 45,
        "overlay_colors": {},
        "overlay_in_screenshots": False,
        "journal": True,
        "journal_text": True,
        "journal_tools": True,
        "journal_max_mb": 5,
        "journal_keep": 4,
        "record_dir": "",
        "record_format": "webm",
        "record_h264_encoder": "auto",
        "record_h264_qp": 23,
        "record_fps": 30,
        "record_max_s": 1800,
        "record_max_side": 0,
        "record_quantizer": 30,
    }


def load(path: str | None = None) -> dict[str, object]:
    """Read user overrides, preserving the historical error field."""
    config_file = path or path_values()["CONFIG_FILE"]
    cfg = defaults()
    try:
        with open(config_file, encoding="utf-8") as stream:  # noqa: PTH123 - keep pathlib off the hook path
            user = json.load(stream)
        if isinstance(user, dict):
            cfg.update({key: value for key, value in user.items() if key in cfg})
    except FileNotFoundError:
        pass
    except Exception as error:
        cfg["_config_error"] = f"{config_file}: {error}"
    return cfg
