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
    "pointer_glide_ms": 0,         # >0: the pointer glides this long to where it clicks or moves (so a screen
                                   # recording shows it travel); 0 = it jumps, as fast as possible
    "task_window": False,          # a task of the HTTP gateway (sandbox/) shows its work live in a terminal window
                                   # of the desktop: True, "maximized", or False (the agent works out of sight)
    "task_window_linger_s": 20,    # ...which stays this long after the agent finished
    "task_window_font_pt": 13,
    "task_cast": False,            # ...and/or is written down as a terminal recording (asciicast v2) in
                                   # <Videos>/pcctl/terminal/: how a machine without a desktop shows the work
    # Performance alerts
    "perf_interval_s": 2.0,
    "perf_alert_min_interval_s": 20,
    "perf_thresholds": {},
    # Post-action screenshot returned by MCP input tools unless the call says otherwise.
    "feedback_screenshot": True,
    # The monitor agents look at and act on when they do not name one: an index (as `pcctl monitors` lists
    # them, 0 = primary) or a connector such as "HDMI-1". 1 = the second monitor, so that the primary one stays
    # the user's; with a single monitor, or a wrong value, it is the primary.
    "default_monitor": 1,
    # Coloured band around the monitors an agent is watching or controlling (orange = Claude, grey = Codex,
    # blue = any other agent). An agent that goes silent loses the band after overlay_hold_s.
    "overlay": True,
    "overlay_hold_s": 45,
    "overlay_colors": {},          # e.g. {"codex": "#7A7A7A"}; keys: claude, codex, other
    "overlay_in_screenshots": False,   # True = agents see the band in their own screenshots
    # Activity journal (~/.local/state/pcctl/activity.jsonl, read with `pcctl log`): one line per operation.
    "journal": True,
    "journal_text": True,          # False = record only the length of typed / clipboard text, commands and
                                   # prompts, not the text
    "journal_tools": True,         # also record what agents do outside pcctl (shell commands, file changes,
                                   # reads, searches, prompts, end of turns), as reported by their hooks
    "journal_max_mb": 5,           # size at which the file is rotated...
    "journal_keep": 4,             # ...and how many rotated files are kept besides the current one
    # Screen recording (`record` tool / `pcctl record`): by default WebM files in <Videos>/pcctl.
    "record_dir": "",
    "record_format": "webm",       # "webm" (VP8) or "mp4" (H.264) when the file name does not say
    "record_h264_encoder": "auto", # "auto" = the graphics card's (nvenc) when it works, else "openh264"
    "record_h264_qp": 23,          # 10..45, lower = better picture and bigger files
    "record_fps": 30,
    "record_max_s": 1800,          # a recording nobody stops ends by itself after this many seconds
    "record_max_side": 0,          # longest side of the video in pixels; 0 = the monitor's resolution
    "record_quantizer": 30,        # 4..63, lower = better picture and bigger files (GNOME's recorder uses 17);
                                   # at 30 a monitor full of moving video takes about 1 MB per second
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
