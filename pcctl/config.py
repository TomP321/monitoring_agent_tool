"""Paths and user-tunable settings (stdlib only; imported by every entry point, keep it light)."""

import json
import os

HOME = os.path.expanduser("~")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BIN = os.path.join(ROOT, "bin", "pcctl")

RUNTIME_DIR = os.path.join(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}", "pcctl")
SOCKET = os.path.join(RUNTIME_DIR, "daemon.sock")
STATE_DIR = os.path.join(os.environ.get("XDG_STATE_HOME") or os.path.join(HOME, ".local", "state"), "pcctl")
CONFIG_FILE = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.join(HOME, ".config"), "pcctl", "config.json")

DEFAULTS = {
    # Screenshots: images are downscaled to fit both limits so that models receive them unresized
    # (coordinates the model reads off the image then map 1:1 onto what pcctl sent).
    "max_side": 1568,
    "max_pixels": 1_150_000,
    "png_max_bytes": 900_000,      # above this an "auto" screenshot is sent as JPEG instead of PNG
    "jpeg_quality": 88,
    # After an input action: wait settle_ms, then until the screen has been still for quiet_ms (cap max_ms).
    "settle_ms": 250,
    "quiet_ms": 180,
    "stable_max_ms": 1800,
    # The Mutter remote-desktop session (orange indicator in the top bar) is closed after this idle time.
    "idle_close_s": 180,
    "clipboard_hold_s": 900,       # ...but kept this long while pcctl owns the clipboard content
    "capture_fps": 30,
    "disable_animations": False,   # True = GNOME animations off while an agent session is open
    "key_delay_ms": 6,
    # Performance alerts
    "perf_interval_s": 2.0,
    "perf_alert_min_interval_s": 20,
    "perf_thresholds": {},
    # Post-action screenshot returned by MCP input tools unless the call says otherwise.
    "feedback_screenshot": True,
}


def load():
    cfg = dict(DEFAULTS)
    try:
        with open(CONFIG_FILE, encoding="utf-8") as f:
            user = json.load(f)
        if isinstance(user, dict):
            cfg.update({k: v for k, v in user.items() if k in DEFAULTS})
    except FileNotFoundError:
        pass
    except Exception as e:  # a broken config file must never take the tool down
        cfg["_config_error"] = f"{CONFIG_FILE}: {e}"
    return cfg
