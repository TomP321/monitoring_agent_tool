"""Public HTTP gateway interfaces."""

import time as time
import uuid as uuid
from http.server import BaseHTTPRequestHandler as BaseHTTPRequestHandler

from .. import sessionlog as sessionlog
from ..client import Client as Client
from . import configuration as configuration
from .auth import load_keys as load_keys
from .command import main as main
from .command import parse_listen as parse_listen
from .definitions import REMOTE_NAMES as REMOTE_NAMES
from .definitions import REMOTE_TOOLS as REMOTE_TOOLS
from .http import make_handler as make_handler
from .models import LockedClient as LockedClient
from .paths import clip_output as clip_output
from .paths import from_url as from_url
from .paths import resolve as resolve
from .paths import session_env as session_env
from .paths import url_path as url_path
from .remote import Remote as Remote
from .remote import RemoteGone as RemoteGone
from .session import RemoteServer as RemoteServer
from .state import Gateway as Gateway


def __getattr__(name: str) -> str:
    if name == "HOME":
        return str(configuration.read().home)
    if name == "JOBS_DIR":
        return str(configuration.read().jobs_dir)
    raise AttributeError(name)
