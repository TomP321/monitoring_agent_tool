"""Public activity journal interfaces."""

from .command import main as main
from .common import (
    CATEGORIES as CATEGORIES,
)
from .common import (
    COLORS as COLORS,
)
from .common import (
    HOOK_OPS as HOOK_OPS,
)
from .common import (
    KEYBOARD_OPS as KEYBOARD_OPS,
)
from .common import (
    LIFECYCLE_OPS as LIFECYCLE_OPS,
)
from .common import (
    OBSERVE_OPS as OBSERVE_OPS,
)
from .common import (
    POINTER_OPS as POINTER_OPS,
)
from .common import (
    TEXT_LIMIT as TEXT_LIMIT,
)
from .common import (
    category as category,
)
from .common import (
    clip as clip,
)
from .common import (
    default_path as default_path,
)
from .common import (
    short_path as short_path,
)
from .common import (
    who as who,
)
from .filters import make_filter as make_filter
from .filters import parse_when as parse_when
from .reading import (
    Tailer as Tailer,
)
from .reading import (
    collect as collect,
)
from .reading import (
    files as files,
)
from .reading import (
    follow as follow,
)
from .reading import (
    parse_line as parse_line,
)
from .reading import (
    read_file as read_file,
)
from .rendering import describe as describe
from .rendering import format_entry as format_entry
from .rendering import print_entries as print_entries
from .requests import request_entry as request_entry
from .requests import window_brief as window_brief
from .summary import format_summary as format_summary
from .summary import sessions as sessions
from .writing import Journal as Journal


def __getattr__(name: str) -> str:
    if name == "FILE":
        return default_path()
    raise AttributeError(name)
