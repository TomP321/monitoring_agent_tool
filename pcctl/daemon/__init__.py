"""Unix socket daemon entry point."""

import os as os
import time as time

from ..configuration import load
from .state import Daemon as Daemon


def main() -> int:
    """Run the desktop daemon with one settings snapshot."""
    return Daemon(load()).serve()
