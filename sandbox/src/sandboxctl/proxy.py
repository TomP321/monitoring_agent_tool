"""Render and migrate the deployment's reverse proxy."""

from __future__ import annotations

import re
import shutil
from importlib import resources
from pathlib import Path

from .common import CliError, out, write_file
from .configuration import Configuration
from .deployment import deployment_from_dir, prepare_proxy_keys, rename_proxy_env
from .ownership import migrate_proxy_ownership, output_directory

PROXY_IMAGE = "jonasal/nginx-certbot:6.2.0-nginx1.31.9-alpine"
PROXY_SERVICE = re.compile(r"(?m)^  proxy:\n(?:[ \t]{4,}[^\n]*\n|\n(?=[ \t]{4,}))*")
PROXY_FILES = (
    "Dockerfile",
    "nginx.conf",
    "nginx.conf.template",
    "routes/sandbox.conf",
    "routes/monitor.conf",
    "logrotate",
)


def template(name: str) -> str:
    """Read a packaged deployment template."""
    resource = resources.files("sandboxctl.templates")
    for part in name.split("/"):
        resource = resource.joinpath(part)
    return resource.read_text(encoding="utf-8")


def write_proxy(d: Path) -> None:
    """Write the build context and create the proxy log directories."""
    for name in PROXY_FILES:
        contents = template(f"nginx/{name}")
        if name == "Dockerfile":
            contents %= {"proxy_image": PROXY_IMAGE}
        write_file(d / "docker" / "nginx" / name, contents)
    for folder in ("log/nginx", "log/letsencrypt"):
        output_directory(d / folder)


def migrate_proxy(configuration: Configuration, d: Path) -> bool:
    """Move an old generated proxy service to the current layout."""
    compose_path = d / "compose.yaml"
    contents = compose_path.read_text(encoding="utf-8")
    service = PROXY_SERVICE.search(contents)
    if service is None or "nginx/user_conf.d" not in service.group():
        return False
    replacement = PROXY_SERVICE.search(template("compose.yaml"))
    if replacement is None:
        raise CliError("missing proxy service in template")
    backup = d / "compose.yaml.before-proxy"
    if not backup.exists():
        write_file(backup, contents)
    write_proxy(d)
    migrate_proxy_ownership(configuration, d)
    deployment = deployment_from_dir(str(d))
    rename_proxy_env(deployment)
    prepare_proxy_keys(deployment)
    previous_config = d / "nginx" / "user_conf.d"
    if previous_config.exists():
        shutil.rmtree(previous_config)
    ignore = d / ".gitignore"
    patterns = ignore.read_text(encoding="utf-8") if ignore.exists() else ""
    if "log/" not in patterns.splitlines():
        write_file(ignore, patterns.rstrip("\n") + ("\n" if patterns else "") + "log/\n")
    write_file(compose_path, contents[: service.start()] + replacement.group() + contents[service.end() :])
    out(f"Migrated the reverse proxy in {d} to docker/nginx (previous Compose file: {backup.name}).")
    return True
