"""Public task interfaces."""

import secrets as secrets
import subprocess as subprocess
import time as time
import uuid as uuid

from . import configuration as configuration
from .configuration import TaskConfiguration as TaskConfiguration
from .execution import command as command
from .execution import create as create
from .execution import reply as reply
from .execution import run_turn as run_turn
from .execution import start_turn as start_turn
from .files import INLINE_FILE as INLINE_FILE
from .files import INLINE_TOTAL as INLINE_TOTAL
from .files import file_blocks as file_blocks
from .files import human as human
from .files import is_text as is_text
from .files import out_files as out_files
from .launcher import launcher as launcher
from .models import TaskError as TaskError
from .results import limit_record as limit_record
from .results import listing as listing
from .results import record_limits as record_limits
from .results import state as state
from .results import summary as summary
from .results import turn_result as turn_result
from .storage import load as load
from .storage import safe_name as safe_name
from .storage import save as save
from .storage import store_files as store_files
from .storage import task_dir as task_dir


def __getattr__(name: str) -> str:
    mapping = {
        "HOME": "home",
        "ROOT": "root",
        "LIMITS": "limits",
        "LAUNCHER": "launcher_url",
        "LAUNCHER_TOKEN_FILE": "launcher_token_file",
    }
    if name in mapping:
        return str(getattr(configuration.read(), mapping[name]))
    raise AttributeError(name)
