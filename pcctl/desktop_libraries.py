"""Load optional GStreamer and pixbuf modules at their point of use."""

from importlib import import_module
from types import ModuleType


def gst_module() -> ModuleType:
    """Load GStreamer 1.0 without initializing a pipeline."""
    import_module("gi").require_version("Gst", "1.0")
    return import_module("gi.repository.Gst")


def pixbuf_module() -> ModuleType:
    """Load the requested GdkPixbuf version."""
    import_module("gi").require_version("GdkPixbuf", "2.0")
    return import_module("gi.repository.GdkPixbuf")
