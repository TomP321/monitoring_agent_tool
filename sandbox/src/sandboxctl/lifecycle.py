"""Deployment lifecycle commands."""

from __future__ import annotations

import shlex
import shutil
import time
from pathlib import Path

from .common import CliError, ask, interactive, out
from .configuration import Configuration
from .connect import base_url
from .deployment import deployment_from_dir, edit_env, read_env
from .engine import compose, discover_engine, engine_call, engine_capture
from .images import IMAGE_TAG, PUBLIC_IMAGE, PUBLIC_REPO, pick_image
from .options import DirectoryOptions, LogsOptions, RemoveOptions, UpgradeOptions


def start(configuration: Configuration, d: Path, timeout: int = 300) -> bool:
    """Start a deployment and wait for readiness."""
    out("Starting the sandbox (the first time the image is downloaded: a few minutes)...")
    if compose(configuration, d, "up", "-d", interactive_io=True) != 0:
        raise CliError(
            f"docker compose up failed; see above. Retry with: cd {shlex.quote(str(d))} && docker compose up -d"
        )
    deadline = time.time() + timeout
    while time.time() < deadline:
        r = compose(configuration, d, "ps", "--format", "{{.Service}} {{.Health}}", "sandbox")
        if "healthy" in r.stdout.split() and "unhealthy" not in r.stdout:
            out("The sandbox is up.")
            return True
        time.sleep(3)
    out(f"The sandbox did not report healthy within {timeout} s: see `docker compose logs sandbox`.")
    return False


def show_status(configuration: Configuration, d: Path) -> None:
    """Display the deployment status."""
    r = compose(configuration, d, "exec", "-T", "sandbox", "sandbox-run", "sandbox-accounts", "status")
    if r.returncode == 0:
        out("\nAccounts in the sandbox:\n" + "\n".join("  " + line for line in r.stdout.strip().splitlines()))


def worker_containers(configuration: Configuration, env: dict[str, str]) -> list[str]:
    """List the containers owned by the deployment launcher."""
    name = env.get("SANDBOX_NAME", "sandbox")
    return engine_capture(
        discover_engine(configuration), "ps", "-aq", "--filter", f"label=sandbox.worker.project={name}"
    ).stdout.split()


def cmd_start(configuration: Configuration, args: DirectoryOptions) -> int:
    """Start the deployment."""
    deployment = deployment_from_dir(args.dir)
    d = deployment.path
    env = read_env(deployment)
    if not start(configuration, d):
        return 1
    out(
        f"Reach it at {base_url(env)}/mcp   (key: sandboxctl key {shlex.quote(args.dir)} list --show;   "
        f"check it: sandboxctl test {shlex.quote(args.dir)})"
    )
    return 0


def cmd_stop(configuration: Configuration, args: DirectoryOptions) -> int:
    """Stop the deployment."""
    deployment = deployment_from_dir(args.dir)
    d = deployment.path
    env = read_env(deployment)
    workers = worker_containers(configuration, env)
    if workers:
        out(f"Stopping {len(workers)} container(s) of tasks and sessions...")
        engine_capture(discover_engine(configuration), "rm", "-f", *workers)
    if compose(configuration, d, "down", interactive_io=True) != 0:
        raise CliError("docker compose down failed; see above")
    nets = engine_capture(
        discover_engine(configuration),
        "network",
        "ls",
        "-q",
        "--filter",
        f"label=sandbox.worker.project={env.get('SANDBOX_NAME', 'sandbox')}",
    ).stdout.split()
    if nets:
        engine_capture(discover_engine(configuration), "network", "rm", *nets)
    out(
        f"Stopped. Files, logins, keys and records are kept; start it again with: sandboxctl start {shlex.quote(args.dir)}"
    )
    return 0


def cmd_upgrade(configuration: Configuration, args: UpgradeOptions) -> int:
    """Upgrade the deployment image."""
    deployment = deployment_from_dir(args.dir)
    d = deployment.path
    env = read_env(deployment)
    old = env.get("SANDBOX_IMAGE", "")
    tag = old.rpartition(":")[2]
    m = IMAGE_TAG.fullmatch(tag)
    new = args.image or (
        pick_image(PUBLIC_IMAGE, cuda=m.group("kind") == "cuda", headless=bool(m.group("headless")))
        if m and old.startswith(PUBLIC_REPO + ":")
        else None
    )
    if not new:
        raise CliError(f"{old} is not one of the published images: say which one to move to with --image")
    pinned = IMAGE_TAG.fullmatch(new.rpartition(":")[2])
    if new == old and pinned and pinned.group("version"):
        out(f"Already on {old}.")
        return 0
    out(f"{old} -> {new}")
    if engine_call(discover_engine(configuration), "pull", new) != 0:
        raise CliError(f"could not pull {new}")
    edit_env(deployment, {"SANDBOX_IMAGE": new})
    workers = worker_containers(configuration, env)
    if workers:
        engine_capture(discover_engine(configuration), "rm", "-f", *workers)
    return 0 if start(configuration, d) else 1


def cmd_remove(configuration: Configuration, args: RemoveOptions) -> int:
    """Remove the deployment and its volumes."""
    deployment = deployment_from_dir(args.dir)
    d = deployment.path
    env = read_env(deployment)
    name = env.get("SANDBOX_NAME", "sandbox")
    if not args.yes:
        if not interactive():
            raise CliError("this deletes the sandbox with its logins, files and records: confirm with --yes")
        if (
            ask(f"Delete sandbox '{name}' in {d}, with its logins, files, keys and records?", ["no", "yes, delete it"])
            != 1
        ):
            out("Nothing removed.")
            return 0
    workers = worker_containers(configuration, env)
    if workers:
        engine_capture(discover_engine(configuration), "rm", "-f", *workers)
    if compose(configuration, d, "down", "-v", "--remove-orphans", interactive_io=True) != 0:
        raise CliError("docker compose down failed; see above. Nothing else was removed.")
    nets = engine_capture(
        discover_engine(configuration), "network", "ls", "-q", "--filter", f"label=sandbox.worker.project={name}"
    ).stdout.split()
    if nets:
        engine_capture(discover_engine(configuration), "network", "rm", *nets)
    shutil.rmtree(d)
    out(f"Sandbox '{name}' removed: containers, volumes and {d}.")
    return 0


def cmd_logs(configuration: Configuration, args: LogsOptions) -> int:
    """Display deployment service logs."""
    deployment = deployment_from_dir(args.dir)
    d = deployment.path
    read_env(deployment)
    return compose(
        configuration,
        d,
        "logs",
        "--tail",
        str(args.tail),
        *(["-f"] if args.follow else []),
        *args.service,
        interactive_io=True,
    )


def cmd_status(configuration: Configuration, args: DirectoryOptions) -> int:
    """Display deployment status."""
    deployment = deployment_from_dir(args.dir)
    d = deployment.path
    env = read_env(deployment)
    out(
        f"Sandbox {env.get('SANDBOX_NAME', 'sandbox')} in {d}\n  image {env.get('SANDBOX_IMAGE', '?')}\n  address {base_url(env)}/mcp"
    )
    r = compose(configuration, d, "ps", "-a", "--format", "{{.Service}}\t{{.State}}\t{{.Health}}")
    rows = [line.split("\t") for line in r.stdout.strip().splitlines() if line.strip()]
    if not rows:
        out(f"  not running: start it with `sandboxctl start {shlex.quote(args.dir)}`")
        return 1
    for row in rows:
        service, state, health = ([*row, "", ""])[:3]
        out(f"  {service:<9} {state}" + (f" ({health})" if health else ""))
    out(f"  {len(worker_containers(configuration, env))} container(s) of tasks and sessions")
    if any(row[0] == "sandbox" and row[1] == "running" for row in rows):
        show_status(configuration, d)
    return 0 if all(row[1] == "running" for row in rows) else 1
