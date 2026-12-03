"""MCP configuration snapshot for one server."""

import os
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from .. import configuration as config


@dataclass(frozen=True, slots=True)
class McpConfiguration:
    """User settings and environment overrides for client feedback."""

    user: Mapping[str, Any]
    headless: bool
    environ: Mapping[str, str]


def read_headless() -> bool:
    """Resolve the sandbox and pcctl headless settings."""
    return (os.environ.get("PCCTL_HEADLESS") or "").strip().lower() in ("1", "true", "yes", "on") or (
        os.environ.get("SANDBOX_DESKTOP") or ""
    ).strip().lower() in ("0", "false", "no", "off")


def read() -> McpConfiguration:
    """Read MCP settings once when starting a server."""
    return McpConfiguration(config.load(), read_headless(), MappingProxyType(dict(os.environ)))
