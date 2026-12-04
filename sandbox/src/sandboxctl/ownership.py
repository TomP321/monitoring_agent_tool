"""Persistent volume ownership and runtime directory migration."""

from __future__ import annotations

import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

from .common import CliError, out
from .configuration import Configuration
from .deployment import deployment_from_dir, read_env
from .engine import compose, discover_engine, engine_call, engine_capture

HOST_FOLDERS = ("records", "sessions", "test-results")
RUNTIME_TMPFS = re.compile(r"(?m)^([ \t]*- )/run/user/[0-9]+:uid=[0-9]+,gid=[0-9]+,mode=0700$")
OWNER = re.compile(r"[0-9]+:[0-9]+")


@dataclass(frozen=True)
class OwnershipPlan:
    """The image identity, mounts and persistent trees that need changing."""

    owner: str
    command: tuple[str, ...]
    changed: tuple[str, ...]
    runtime: str | None


def migration_mounts(d: Path, project: str, *, workers: bool) -> tuple[list[str], list[str]]:
    """Build mounts and their container paths for the ownership check.

    Args:
        d: the deployment directory.
        project: the Compose project name.
        workers: whether the launcher's workers volume exists yet.

    Returns:
        The `--volume` arguments and the container paths to check.
    """
    mounts: list[str] = []
    paths = ["/home/agent", "/home/agent/work/tasks"]
    # mounting a missing volume by name would create it outside Compose, which then warns on every start
    if workers:
        mounts += ["--volume", f"{project}_workers:/workers"]
        paths.append("/workers")
    for folder in HOST_FOLDERS:
        if (d / folder).is_dir():
            target = f"/ownership/{folder}"
            mounts += ["--volume", f"{d / folder}:{target}"]
            paths.append(target)
    return mounts, paths


def check_ownership(configuration: Configuration, d: Path) -> OwnershipPlan:
    """Check persistent owners for the deployment image."""
    env = read_env(deployment_from_dir(str(d)))
    project = env.get("SANDBOX_NAME", "sandbox")
    workers = engine_capture(discover_engine(configuration), "volume", "inspect", f"{project}_workers").returncode == 0
    mounts, paths = migration_mounts(d, project, workers=workers)
    command = ["run", "--rm", "--no-deps", "-T", "--user", "root", *mounts]
    result = compose(
        configuration,
        d,
        *command,
        "--entrypoint",
        "sh",
        "sandbox",
        "-ec",
        'printf "%s:%s\\n" "$(id -u agent)" "$(id -g agent)"; stat -c "%u:%g" -- "$@"',
        "ownership",
        *paths,
    )
    owners = result.stdout.splitlines()
    if result.returncode != 0 or len(owners) != len(paths) + 1 or not all(OWNER.fullmatch(o) for o in owners):
        raise CliError(f"cannot check ownership in {d}: {result.stderr.strip() or 'unexpected owner report'}")
    owner = owners[0]
    changed = tuple(path for path, current in zip(paths, owners[1:]) if current != owner)
    return OwnershipPlan(owner, tuple(command), changed, updated_runtime(d, owner))


def migrate_ownership(plan: OwnershipPlan, configuration: Configuration, d: Path) -> None:
    """Apply the ownership plan before starting the services."""
    if plan.changed:
        out(f"Giving persistent sandbox files to {plan.owner}...")
        if (
            compose(
                configuration,
                d,
                *plan.command,
                "--entrypoint",
                "chown",
                "sandbox",
                "-hR",
                plan.owner,
                *plan.changed,
                interactive_io=True,
            )
            != 0
        ):
            raise CliError(f"cannot change sandbox file ownership in {d}")
    if plan.runtime is not None:
        (d / "compose.yaml").write_text(plan.runtime, encoding="utf-8")


def updated_runtime(d: Path, owner: str) -> str | None:
    """Match a generated Compose runtime tmpfs to the actual image user."""
    uid, gid = owner.split(":")
    path = d / "compose.yaml"
    contents = path.read_text(encoding="utf-8")
    updated = RUNTIME_TMPFS.sub(rf"\g<1>/run/user/{uid}:uid={uid},gid={gid},mode=0700", contents)
    return updated if contents != updated else None


def remove_directory(configuration: Configuration, d: Path, image: str) -> None:
    """Delete the deployment, using its image for inaccessible files if necessary."""
    try:
        shutil.rmtree(d)
        return
    except PermissionError:
        pass
    if not image:
        raise CliError(f"cannot remove files in {d}: SANDBOX_IMAGE is missing")
    out(f"Removing files in {d} that belong to another user...")
    if (
        engine_call(
            discover_engine(configuration),
            "run",
            "--rm",
            "--user",
            "root",
            "--entrypoint",
            "find",
            "--volume",
            f"{d}:/deployment",
            image,
            "/deployment",
            "-mindepth",
            "1",
            "-delete",
        )
        != 0
    ):
        raise CliError(f"cannot remove files in {d}")
    shutil.rmtree(d)


def output_directory(path: Path) -> None:
    """Create a host output directory writable by UID 10001."""
    path.mkdir(parents=True, exist_ok=True)
    if os.getuid() == 0:
        os.chown(path, 10001, 10001)
    elif os.getuid() != 10001:
        path.chmod(0o777)


def migrate_proxy_ownership(configuration: Configuration, d: Path) -> None:
    """Stop the old proxy and transfer its persistent certificate volumes."""
    stopped = compose(configuration, d, "stop", "proxy")
    if stopped.returncode != 0:
        raise CliError(f"cannot stop the old proxy in {d}: {stopped.stderr.strip()}")
    if (
        compose(
            configuration,
            d,
            "run",
            "--rm",
            "--no-deps",
            "-T",
            "--user",
            "root",
            "--entrypoint",
            "chown",
            "proxy",
            "-hR",
            "10001:10001",
            "/etc/letsencrypt",
            "/etc/local_ca",
            interactive_io=True,
        )
        != 0
    ):
        raise CliError(f"cannot change certificate volume ownership in {d}")
