from __future__ import annotations

import hashlib
import os
import re
import secrets as secrets_mod
from dataclasses import dataclass
from pathlib import Path

from .common import CliError, _edit_lines, _write

KEY_RE = re.compile(r"^[A-Za-z0-9_-]{24,}$")


NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,39}$")


def new_key() -> str:
    return "sbx_" + secrets_mod.token_urlsafe(32)


@dataclass(frozen=True)
class DeploymentSettings:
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
    name: str
    value: str

    @property
    def digest(self) -> str:
        return hashlib.sha256(self.value.encode()).hexdigest()


@dataclass(frozen=True)
class Deployment:
    path: Path

    @classmethod
    def from_dir(cls, directory: str) -> Deployment:
        return cls(Path(os.path.abspath(directory)))  # noqa: PTH100 - preserve lexical paths, not symlink targets

    def keys_path(self) -> Path:
        return self.path / "secrets" / "api_keys"

    def read_keys(self) -> dict[str, ApiKey]:
        """{name: key} of a deployment (the only place where the keys are in clear, mode 600)."""
        keys = {}
        try:
            with self.keys_path().open(encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line and not line.startswith("#"):
                        name, _, key = line.partition(":")
                        keys[name] = ApiKey(name, key)
        except FileNotFoundError:
            pass
        return keys

    def write_keys(self, keys: dict[str, ApiKey]) -> None:
        """The three views of the keys: the list in clear for the owner, the map nginx checks requests against,
        and the digests the gateway inside the sandbox checks them against again (so that the agents working in
        the sandbox cannot read the keys that open it)."""
        _write(
            self.keys_path(),
            "# name:key, managed by `sandboxctl key`. These keys open the sandbox: keep them private.\n"
            + "".join(f"{k.name}:{k.value}\n" for _, k in sorted(keys.items())),
            0o600,
        )
        _write(
            self.path / "nginx" / "keys" / "api_keys.map",
            "# Written by sandboxctl: do not edit.\n"
            + "".join(f'"{k.value}" "{k.name}";\n' for _, k in sorted(keys.items())),
            0o600,
        )
        _write(
            self.path / "secrets" / "gateway" / "api_keys",
            "# Written by sandboxctl: do not edit.\n"
            + "".join(f"{k.name}:sha256:{k.digest}\n" for _, k in sorted(keys.items())),
            0o644,
        )
        (self.path / "secrets").chmod(0o700)
        (self.path / "secrets" / "gateway").chmod(0o755)
        (self.path / "nginx" / "keys").chmod(0o700)

    def launcher_token(self) -> None:
        """The token with which the gateway asks the launcher for a task's container (kept if it exists)."""
        path = self.path / "secrets" / "launcher" / "token"
        if not path.exists():
            _write(path, secrets_mod.token_urlsafe(32) + "\n", 0o644)
        (path.parent).chmod(0o755)

    def env(self) -> dict[str, str]:
        env = {}
        try:
            with (self.path / ".env").open(encoding="utf-8") as f:
                for line in f:
                    if "=" in line and not line.lstrip().startswith("#"):
                        k, v = line.rstrip("\n").split("=", 1)
                        env[k.strip()] = v.strip()
        except FileNotFoundError:
            raise CliError(
                f"{self.path} is not a deployment (no .env): create it with `sandboxctl init {self.path} ...`"
            ) from None
        return env

    def edit_env(self, values: dict[str, str]) -> None:
        _edit_lines(self.path / ".env", values, 0o644)

    def edit_accounts(self, values: dict[str, str]) -> None:
        _edit_lines(self.path / "secrets" / "accounts.env", values, 0o600)

    def write_env(self, settings: DeploymentSettings, limits: dict[str, str]) -> None:
        env = {**settings.environment(), **limits}
        _write(
            self.path / ".env",
            "# Written by sandboxctl init: settings of this deployment (no secrets here).\n"
            + "".join(f"{k}={v}\n" for k, v in env.items()),
        )

    def read_accounts(self) -> dict[str, str]:
        vals = {}
        try:
            with (self.path / "secrets" / "accounts.env").open(encoding="utf-8") as f:
                for line in f:
                    if "=" in line and not line.lstrip().startswith("#"):
                        k, v = line.rstrip("\n").split("=", 1)
                        vals[k.strip()] = v.strip()
        except FileNotFoundError:
            pass
        return vals
