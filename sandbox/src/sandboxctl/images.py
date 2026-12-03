"""Image names and variants."""

from __future__ import annotations

import re
from enum import Enum

from . import VERSION

DEFAULT_TAG = "agent-sandbox"


PUBLIC_REPO = "tomp32/agent-sandbox"


PUBLIC_IMAGE = f"{PUBLIC_REPO}:{VERSION}-cpu"


IMAGE_TAG = re.compile(r"(?:(?P<version>.+)-)?(?P<kind>cpu|cuda)(?P<headless>-headless)?")


class ImageKind(str, Enum):
    """Image kind values."""

    PLAIN = "plain"
    CUDA = "cuda"


def variant_tag(tag: str, variant: ImageKind, *, desktop: bool = True) -> str:
    """Return the tag for an image variant."""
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


def pick_image(image: str, *, cuda: bool = False, headless: bool = False) -> str:
    """Choose the image matching the requested variants."""
    if not (cuda or headless):
        return image
    name, sep, tag = image.rpartition(":")
    m = IMAGE_TAG.fullmatch(tag) if sep and "/" not in tag else None
    if not m:
        return variant_tag(image, ImageKind.CUDA if cuda else ImageKind.PLAIN, desktop=not headless)
    kind = "cuda" if cuda or m.group("kind") == "cuda" else "cpu"
    return (
        f"{name}:"
        + (f"{m.group('version')}-" if m.group("version") else "")
        + kind
        + ("-headless" if headless or m.group("headless") else "")
    )
