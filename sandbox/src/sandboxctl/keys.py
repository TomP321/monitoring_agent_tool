"""Manage deployment API keys."""

from __future__ import annotations

import shlex
import shutil
from pathlib import Path

from .common import CliError, out
from .configuration import Configuration
from .deployment import KEY_RE, NAME_RE, ApiKey, deployment_from_dir, new_key, read_env, read_keys, write_keys
from .engine import discover_engine, engine_capture
from .options import KeyOptions


def reload_proxy(configuration: Configuration, d: Path) -> None:
    """Reload the deployment proxy configuration."""
    if not shutil.which("docker") and not configuration.environ.get("SANDBOX_DOCKER"):
        return
    r = engine_capture(discover_engine(configuration), "compose", "kill", "-s", "HUP", "proxy", cwd=d)
    if r.returncode == 0:
        out("  proxy reloaded: the change is in effect")
    else:
        why = (r.stderr or r.stdout).strip().splitlines()[-1:] or ["unknown error"]
        out(
            f"  the proxy was NOT reloaded ({why[0][:160]}).\n"
            f"  If it is running, the change takes effect after:  cd {shlex.quote(str(d))} && docker compose kill -s HUP proxy"
        )


def cmd_key(configuration: Configuration, args: KeyOptions) -> int:
    """Dispatch the API key command."""
    deployment = deployment_from_dir(args.dir)
    d = deployment.path
    read_env(deployment)
    keys = read_keys(deployment, validate=args.action == "sync")
    if args.action == "sync":
        value = (configuration.environ.get("SANDBOX_API_KEY") or "").strip()
        name = args.name or "admin"
        if not value:
            out("SANDBOX_API_KEY is not set: nothing to do.")
            return 0
        if not NAME_RE.fullmatch(name):
            raise CliError("give the key a name: letters, digits, dots, dashes and underscores")
        if not KEY_RE.fullmatch(value):
            raise CliError("SANDBOX_API_KEY: at least 24 characters of letters, digits, - and _")
        if keys.get(name) == ApiKey(name, value):
            out(f"API key '{name}' already matches SANDBOX_API_KEY.")
            return 0
        keys[name] = ApiKey(name, value)
        write_keys(deployment, keys)
        out(f"API key '{name}' set from SANDBOX_API_KEY.")
        reload_proxy(configuration, d)
        return 0
    if args.action == "list":
        if not keys:
            out("No API keys: nobody can reach this sandbox. Add one with `sandboxctl key DIR add NAME`.")
        for n, k in sorted(keys.items()):
            out(f"{n:24} {k.value if args.show else k.value[:8] + '…' + k.value[-4:]}")
        return 0
    if not args.name or not NAME_RE.fullmatch(args.name):
        raise CliError("give the key a name: letters, digits, dots, dashes and underscores")
    if args.action == "add":
        if args.name in keys and not args.rotate:
            raise CliError(f"a key named {args.name} exists (use --rotate to replace it)")
        key = args.value or new_key()
        if not KEY_RE.fullmatch(key):
            raise CliError("a key must be at least 24 characters of letters, digits, - and _")
        keys[args.name] = ApiKey(args.name, key)
        write_keys(deployment, keys)
        out(f"API key '{args.name}':\n  {key}")
    else:
        if args.name not in keys:
            raise CliError(f"no key named {args.name}")
        del keys[args.name]
        write_keys(deployment, keys)
        out(f"API key '{args.name}' revoked.")
    reload_proxy(configuration, d)
    return 0
