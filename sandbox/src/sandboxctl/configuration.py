"""Configuration read at the CLI entry point."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType


@dataclass(frozen=True)
class Configuration:
    """A snapshot of the invoking process's environment."""

    environ: Mapping[str, str]

    @classmethod
    def from_env(cls) -> Configuration:
        """Read the environment once for the command."""
        return cls(MappingProxyType(dict(os.environ)))
