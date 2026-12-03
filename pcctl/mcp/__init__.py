"""Public MCP server interfaces."""

from .. import agent as agent
from .. import configuration as config  # noqa: F401 - compatibility for existing clients
from ..client import Client as Client
from . import configuration as configuration
from .definitions import DESKTOP_TOOLS as DESKTOP_TOOLS
from .definitions import TOOLS as TOOLS
from .definitions import schema as schema
from .formatting import format_history as format_history
from .formatting import format_recording as format_recording
from .formatting import format_windows as format_windows
from .instructions import HEADLESS_INSTRUCTIONS as HEADLESS_INSTRUCTIONS
from .instructions import INSTRUCTIONS as INSTRUCTIONS
from .instructions import LOOK_ALWAYS as LOOK_ALWAYS
from .instructions import LOOK_ON_REQUEST as LOOK_ON_REQUEST
from .instructions import feedback_default as feedback_default
from .instructions import for_client as for_client
from .models import ToolError as ToolError
from .stdio import PROTOCOLS as PROTOCOLS
from .stdio import Server as Server
from .stdio import main as main


def __getattr__(name: str) -> bool:
    if name == "HEADLESS":
        return configuration.read_headless()
    raise AttributeError(name)
