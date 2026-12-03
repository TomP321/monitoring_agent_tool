"""Gateway settings and static limits."""

import os
import re
from dataclasses import dataclass
from pathlib import Path

from .. import configuration as config
from ..mcp import configuration as mcp_config
from ..tasks import configuration as task_config

MAX_BODY = 32 * 1024 * 1024
SESSION_IDLE_S = 12 * 3600
MAX_SESSIONS = 64
OUTPUT_LIMIT = 30_000
INLINE_FILE_LIMIT = 256 * 1024
LOCAL_TOOLS = frozenset({"task"})
PREFIX_RE = re.compile(r"^/s/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
FORWARD_TIMEOUT = 2100


@dataclass(frozen=True, slots=True)
class GatewayConfiguration:
    """Paths, request limits and the settings shared by all remote sessions."""

    home: Path
    jobs_dir: Path
    sessions_dir: Path
    max_upload: int
    session_containers: bool
    keys_file: str | None
    mcp: mcp_config.McpConfiguration
    tasks: task_config.TaskConfiguration


def read() -> GatewayConfiguration:
    """Capture configuration before starting the HTTP listener."""
    user = mcp_config.read()
    state = Path(config.STATE_DIR)
    return GatewayConfiguration(
        Path.home(),
        state / "jobs",
        Path(os.environ.get("PCCTL_SESSIONS_DIR") or state / "sessions"),
        int(os.environ.get("PCCTL_GATEWAY_MAX_UPLOAD_MB") or 8192) * 1024 * 1024,
        (os.environ.get("PCCTL_SESSION_CONTAINERS") or "").strip().lower() in ("1", "true", "yes", "on"),
        os.environ.get("PCCTL_GATEWAY_KEYS"),
        user,
        task_config.read(),
    )
