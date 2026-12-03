"""Immutable configuration and compatibility path access."""

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

from . import configuration_values


@dataclass(frozen=True, slots=True)
class Configuration(Mapping[str, object]):
    """A snapshot of pcctl paths and user settings."""

    home: Path
    root: Path
    bin: Path
    runtime_dir: Path
    socket: Path
    state_dir: Path
    config_file: Path
    settings: Mapping[str, object]

    def __getitem__(self, key: str) -> object:
        return self.settings[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self.settings)

    def __len__(self) -> int:
        return len(self.settings)


def load() -> Configuration:
    """Read configuration and paths together once."""
    paths = configuration_values.path_values()
    return Configuration(
        Path(paths["HOME"]),
        Path(paths["ROOT"]),
        Path(paths["BIN"]),
        Path(paths["RUNTIME_DIR"]),
        Path(paths["SOCKET"]),
        Path(paths["STATE_DIR"]),
        Path(paths["CONFIG_FILE"]),
        MappingProxyType(configuration_values.load(paths["CONFIG_FILE"])),
    )


def __getattr__(name: str) -> str:
    return configuration_values.__getattr__(name)
