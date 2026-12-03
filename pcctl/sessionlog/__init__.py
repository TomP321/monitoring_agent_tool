"""Session log compatibility imports."""

import time as time

from .common import TEXT_KEEP as TEXT_KEEP
from .common import flat as flat
from .common import stamp as stamp
from .storage import SessionLog as SessionLog
from .storage import default_root as default_root


def __getattr__(name: str) -> str:
    if name == "ROOT":
        return default_root()
    raise AttributeError(name)
