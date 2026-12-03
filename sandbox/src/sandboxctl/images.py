from __future__ import annotations

import re
from enum import Enum

from . import VERSION

DEFAULT_TAG = "agent-sandbox"  # what `build` makes when no tag is given


PUBLIC_REPO = "tomp32/agent-sandbox"


PUBLIC_IMAGE = (
    f"{PUBLIC_REPO}:{VERSION}-cpu"  # what `init` runs when no image is given: this release, which never changes
)


IMAGE_TAG = re.compile(r"(?:(?P<version>.+)-)?(?P<kind>cpu|cuda)(?P<headless>-headless)?")


class ImageKind(str, Enum):
    PLAIN = "plain"
    CUDA = "cuda"


def variant_tag(tag: str, variant: ImageKind, desktop: bool = True) -> str:
    """agent-sandbox:cpu -> agent-sandbox:cuda (the published pair), and without the desktop
    agent-sandbox:cpu-headless / agent-sandbox:cuda-headless; agent-sandbox:1 -> agent-sandbox:1-cuda,
    agent-sandbox:1-headless, agent-sandbox:1-cuda-headless; a name without a tag -> name:cuda, name:headless,
    name:cuda-headless."""
    suffix = "-headless" if not desktop else ""
    if variant == ImageKind.PLAIN:
        if not suffix:
            return tag
        name, sep, version = tag.rpartition(":")
        return f"{tag}{suffix}" if sep and "/" not in version else f"{tag}:headless"
    name, sep, version = tag.rpartition(":")
    if sep and version == "cpu":
        return f"{name}:cuda{suffix}"
    return f"{tag}-cuda{suffix}" if sep and "/" not in version else f"{tag}:cuda{suffix}"


def pick_image(image: str, cuda: bool = False, headless: bool = False) -> str:
    """The versions of an image: plain (PCs and Apple Silicon Macs) or with CUDA (--cuda), each also without
    the desktop (--headless). NAME:1.4.0-cpu -> :1.4.0-cuda, :1.4.0-cpu-headless, :1.4.0-cuda-headless; the
    same for NAME:cpu; any other tag gets the suffixes `build` gives it (NAME:1 -> NAME:1-cuda-headless)."""
    if not (cuda or headless):
        return image
    name, sep, tag = image.rpartition(":")
    m = IMAGE_TAG.fullmatch(tag) if sep and "/" not in tag else None
    if not m:
        return variant_tag(image, ImageKind.CUDA if cuda else ImageKind.PLAIN, not headless)
    kind = "cuda" if cuda or m.group("kind") == "cuda" else "cpu"
    return (
        f"{name}:"
        + (f"{m.group('version')}-" if m.group("version") else "")
        + kind
        + ("-headless" if headless or m.group("headless") else "")
    )
