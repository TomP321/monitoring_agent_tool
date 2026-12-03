"""Read and write deployment records."""

from __future__ import annotations

import hashlib
import os
import re
import secrets as secrets_mod
from dataclasses import dataclass
from pathlib import Path

from .common import CliError, edit_lines, write_file

KEY_RE = re.compile(r"^[A-Za-z0-9_-]{24,}$")


NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,39}$")


def new_key() -> str:
    """Generate a deployment API key."""
    return "sbx_" + secrets_mod.token_urlsafe(32)


@dataclass(frozen=True)
class DeploymentSettings:
    """Settings rendered into a deployment environment."""

    name: str
    image: str
    domain: str
    resolution: str
    timezone: str
    email: str
    staging: bool
    local_ca: bool
    bind: str
    http_port: int
    https_port: int
    gpu: bool

    def environment(self) -> dict[str, str]:
        """Render settings as environment variables."""
        files = ["compose.yaml", "compose.gpu.yaml"] if self.gpu else ["compose.yaml"]
        return {
            "SANDBOX_NAME": self.name,
            "SANDBOX_IMAGE": self.image,
            "SANDBOX_DOMAIN": self.domain,
            "SANDBOX_RESOLUTION": self.resolution,
            "TZ": self.timezone,
            "CERTBOT_EMAIL": self.email,
            "STAGING": "1" if self.staging else "0",
            "USE_LOCAL_CA": "1" if self.local_ca else "0",
            "BIND_ADDRESS": self.bind,
            "HTTP_PORT": str(self.http_port),
            "HTTPS_PORT": str(self.https_port),
            "COMPOSE_FILE": ":".join(files),
        }


@dataclass(frozen=True)
class ApiKey:
    """A named deployment API key."""

    name: str
    value: str

    @property
    def digest(self) -> str:
        """Return the SHA-256 digest of the key."""
        return hashlib.sha256(self.value.encode()).hexdigest()


@dataclass(frozen=True)
class Deployment:
    """The path of a deployment."""

    path: Path


def deployment_from_dir(directory: str) -> Deployment:
    """Create a deployment value from a directory name."""
    return Deployment(Path(os.path.abspath(directory)))  # noqa: PTH100 - preserve lexical paths, not symlink targets


def keys_path(state: Deployment) -> Path:
    """Return the path of the API key list."""
    return state.path / "secrets" / "api_keys"


def read_keys(state: Deployment, *, validate: bool = False) -> dict[str, ApiKey]:
    """Read the named deployment API keys."""
    keys = {}
    try:
        with keys_path(state).open(encoding="utf-8") as f:
            for number, line in enumerate(f, 1):
                line = line.strip()
                if line and not line.startswith("#"):
                    name, unused_separator, key = line.partition(":")
                    if validate and (not NAME_RE.fullmatch(name) or not KEY_RE.fullmatch(key)):
                        raise CliError(f"{keys_path(state)}: invalid API key record on line {number}")
                    keys[name] = ApiKey(name, key)
    except FileNotFoundError:
        pass
    except UnicodeError as e:
        if not validate:
            raise
        raise CliError(f"{keys_path(state)}: invalid text") from e
    return keys


def write_keys(state: Deployment, keys: dict[str, ApiKey]) -> None:
    """Write the deployment key files."""
    write_file(
        keys_path(state),
        "# name:key, managed by `sandboxctl key`. These keys open the sandbox: keep them private.\n"
        + "".join(f"{k.name}:{k.value}\n" for unused_name, k in sorted(keys.items())),
        0o600,
    )
    write_file(
        state.path / "nginx" / "keys" / "api_keys.map",
        "# Written by sandboxctl: do not edit.\n"
        + "".join(f'"{k.value}" "{k.name}";\n' for unused_name, k in sorted(keys.items())),
        0o600,
    )
    write_file(
        state.path / "secrets" / "gateway" / "api_keys",
        "# Written by sandboxctl: do not edit.\n"
        + "".join(f"{k.name}:sha256:{k.digest}\n" for unused_name, k in sorted(keys.items())),
        0o644,
    )
    (state.path / "secrets").chmod(0o700)
    (state.path / "secrets" / "gateway").chmod(0o755)
    (state.path / "nginx" / "keys").chmod(0o700)


def launcher_token(state: Deployment) -> None:
    """Ensure the deployment has a launcher token."""
    path = state.path / "secrets" / "launcher" / "token"
    if not path.exists():
        write_file(path, secrets_mod.token_urlsafe(32) + "\n", 0o644)
    (path.parent).chmod(0o755)


def read_env(state: Deployment) -> dict[str, str]:
    """Read the deployment environment file."""
    env = {}
    try:
        with (state.path / ".env").open(encoding="utf-8") as f:
            for line in f:
                if "=" in line and not line.lstrip().startswith("#"):
                    k, v = line.rstrip("\n").split("=", 1)
                    env[k.strip()] = v.strip()
    except FileNotFoundError:
        raise CliError(
            f"{state.path} is not a deployment (no .env): create it with `sandboxctl init {state.path} ...`"
        ) from None
    return env


def edit_env(state: Deployment, values: dict[str, str]) -> None:
    """Update the deployment environment file."""
    edit_lines(state.path / ".env", values, 0o644)


def edit_accounts(state: Deployment, values: dict[str, str]) -> None:
    """Update the deployment account settings."""
    edit_lines(state.path / "secrets" / "accounts.env", values, 0o600)


def write_env(state: Deployment, settings: DeploymentSettings, limits: dict[str, str]) -> None:
    """Render the deployment environment file."""
    env = {**settings.environment(), **limits}
    write_file(
        state.path / ".env",
        "# Written by sandboxctl init: settings of this deployment (no secrets here).\n"
        + "".join(f"{k}={v}\n" for k, v in env.items()),
    )


def read_accounts(state: Deployment) -> dict[str, str]:
    """Read the deployment account settings."""
    vals = {}
    try:
        with (state.path / "secrets" / "accounts.env").open(encoding="utf-8") as f:
            for line in f:
                if "=" in line and not line.lstrip().startswith("#"):
                    k, v = line.rstrip("\n").split("=", 1)
                    vals[k.strip()] = v.strip()
    except FileNotFoundError:
        pass
    return vals
