"""Resolve init options from a deployment environment."""

from __future__ import annotations

from .accounts import LOGIN_METHODS
from .common import CliError
from .options import InitOptions


def env_port(env: dict[str, str], key: str) -> int | None:
    """Read an optional port with a reported validation error."""
    value = env.get(key)
    if not value:
        return None
    try:
        port = int(value)
    except ValueError:
        raise CliError(f"{key} must be a port number") from None
    if not 1 <= port <= 65535:
        raise CliError(f"{key} must be a port number between 1 and 65535")
    return port


def merge_options(args: InitOptions, env: dict[str, str]) -> None:
    """Fill options not supplied on the command line from .env."""
    args.domain = args.domain or (None if args.local else env.get("SERVER_NAME"))
    args.email = args.email or env.get("CERTBOT_EMAIL")
    args.image = args.image or env.get("SANDBOX_IMAGE")
    args.name = args.name or env.get("SANDBOX_NAME")
    args.gpu = args.gpu or "compose.gpu.yaml" in env.get("COMPOSE_FILE", "").split(":")
    args.local_ca = args.local_ca or env.get("NGINX_USE_LOCAL_CA") == "1"
    args.staging = args.staging or env.get("NGINX_STAGING") == "1"
    args.resolution = args.resolution or env.get("SANDBOX_RESOLUTION")
    args.tz = args.tz or env.get("TZ")
    args.bind = args.bind or (None if args.local else env.get("BIND_ADDRESS"))
    args.http_port = args.http_port if args.http_port is not None else env_port(env, "HTTP_PORT")
    args.https_port = args.https_port if args.https_port is not None else env_port(env, "HTTPS_PORT")
    args.claude = args.claude or env.get("CLAUDE_LOGIN") or None
    args.codex = args.codex or env.get("CODEX_LOGIN") or None
    for key, method in (("CLAUDE_LOGIN", args.claude), ("CODEX_LOGIN", args.codex)):
        if method is not None and method not in LOGIN_METHODS:
            raise CliError(f"{key} must be one of {', '.join(LOGIN_METHODS)}")
