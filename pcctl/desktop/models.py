"""Typed desktop session and monitor values."""

import threading
from dataclasses import dataclass
from typing import Any

type Wire = dict[str, Any]
type Selector = int | str | None
type Pointer = tuple[int, float, float]
type Clipboard = tuple[bytes, list[str]]

RD = "org.gnome.Mutter.RemoteDesktop"
RD_PATH = "/org/gnome/Mutter/RemoteDesktop"
RS = RD + ".Session"
SC = "org.gnome.Mutter.ScreenCast"
SC_PATH = "/org/gnome/Mutter/ScreenCast"
DC = "org.gnome.Mutter.DisplayConfig"
DC_PATH = "/org/gnome/Mutter/DisplayConfig"
PROPS = "org.freedesktop.DBus.Properties"

TEXT_MIMES = ("text/plain;charset=utf-8", "UTF8_STRING", "text/plain", "STRING", "TEXT")
IMAGE_MIMES = ("image/png", "image/jpeg", "image/bmp")


class DesktopError(RuntimeError):
    """A desktop operation could not complete."""


@dataclass(init=False)
class Monitor:
    """Geometry and ongoing frame capture state."""

    index: int
    connector: str
    name: str
    x: int
    y: int
    w: int
    h: int
    scale: float
    primary: bool
    stream: str | None
    node: int | None
    pipeline: Any
    converter: Any
    conv_lock: threading.Lock
    cond: threading.Condition
    sample: Any
    seq: int
    t: float
    px_w: int
    px_h: int
    cache: tuple[int | None, Any]

    def __init__(
        self,
        index: int,
        connector: str,
        name: str,
        x: int,
        y: int,
        w: int,
        h: int,
        scale: float,
        primary: bool,  # noqa: FBT001 - retain positional signature
    ) -> None:
        self.index, self.connector, self.name = index, connector, name
        self.x, self.y, self.w, self.h, self.scale, self.primary = x, y, w, h, scale, primary
        self.stream = None
        self.node = None
        self.pipeline = None
        self.converter = None
        self.conv_lock = threading.Lock()
        self.cond = threading.Condition()
        self.sample = None
        self.seq = 0
        self.t = 0.0
        self.px_w, self.px_h = 0, 0
        self.cache = (None, None)

    def info(self) -> Wire:
        """Describe the monitor with its pixel and logical sizes."""
        return {
            "index": self.index,
            "connector": self.connector,
            "name": self.name,
            "x": self.x,
            "y": self.y,
            "width": self.px_w or round(self.w * self.scale),
            "height": self.px_h or round(self.h * self.scale),
            "logical_width": self.w,
            "logical_height": self.h,
            "scale": self.scale,
            "primary": self.primary,
        }


@dataclass
class Session:
    """One Mutter remote desktop and screencast session."""

    rd: str
    mons: list[Monitor]
    subs: list[int]
    gen: int
    sc: str | None = None
    clipboard: bool = False
