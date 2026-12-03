"""Recording format and encoder selection."""

from collections.abc import Callable
from types import MappingProxyType

from ..desktop import DesktopError
from ..desktop_libraries import gst_module

FORMATS = MappingProxyType({"webm": (".webm", ".mkv"), "mp4": (".mp4", ".m4v", ".mov")})
H264_ENCODERS = ("nvenc", "openh264")


def format_of(path: object) -> str | None:
    """Container format implied by a file name, or None."""
    low = str(path or "").lower()
    return next((fmt for fmt, exts in FORMATS.items() if low.endswith(exts)), None)


def encoder_chains(
    fmt: str,
    fps: int,
    threads: int,
    quantizer: int,
    h264_qp: int,
    limit_s: float,
    prefer: str = "auto",
    available: Callable[[str], bool] | None = None,
) -> list[tuple[str, str]]:
    """Return candidate encoder and muxer chains in preference order."""
    if fmt == "webm":
        return [
            (
                "vp8",
                f"vp8enc name=enc cpu-used=16 max-quantizer={quantizer} deadline=1 threads={threads} "
                f"static-threshold=1000 buffer-size=20000 keyframe-max-dist={fps * 4} ! queue ! webmmux",
            )
        ]
    if available is None:
        Gst = gst_module()

        def available(name: str) -> bool:
            return Gst.ElementFactory.find(name) is not None

    # Reserve space for the MP4 index so an interrupted recording stays playable.
    mux = (
        f"h264parse ! queue ! mp4mux reserved-max-duration={int((limit_s + 30) * 1e9)} "
        f"reserved-moov-update-period=1000000000 reserved-bytes-per-sec={max(550, fps * 40)}"
    )
    chains = {
        "nvenc": (
            "nvh264enc",
            f"video/x-raw,format=NV12 ! nvh264enc name=enc preset=p4 tune=high-quality "
            f"rc-mode=constqp qp-const={h264_qp} gop-size={fps * 4} bframes=0 ! {mux}",
        ),
        "openh264": (
            "openh264enc",
            f"video/x-raw,format=I420 ! openh264enc name=enc usage-type=screen "
            f"rate-control=off qp-min={h264_qp} qp-max={h264_qp} complexity=low "
            f"multi-thread={threads} gop-size={fps * 4} ! {mux}",
        ),
    }
    order = [prefer] if prefer in chains else list(H264_ENCODERS)
    out = [(f"h264 ({name})", chains[name][1]) for name in order if available(chains[name][0])]
    if not out:
        raise DesktopError("no H.264 encoder is available here (nvh264enc, openh264enc): record to .webm instead")
    return out
