"""Deployment lifecycle commands."""

from __future__ import annotations

import re
import shlex
import time
from pathlib import Path

from .common import CliError, ask, interactive, out
from .configuration import Configuration
from .connect import base_url
from .deployment import deployment_from_dir, edit_env, read_env
from .engine import compose, discover_engine, engine_call, engine_capture
from .images import IMAGE_TAG, PUBLIC_IMAGE, PUBLIC_REPO, pick_image
from .options import DirectoryOptions, LogsOptions, RemoveOptions, UpgradeOptions
from .ownership import check_ownership, migrate_ownership, remove_directory
from .proxy import migrate_proxy


def start(configuration: Configuration, d: Path, timeout: int = 300) -> bool:
    """Start a deployment and wait for readiness."""
    out("Starting the sandbox (the first time the image is downloaded: a few minutes)...")
    read_env(deployment_from_dir(str(d)))
    if not (d / "compose.yaml").is_file():
        raise CliError(f"{d} is not initialized: run sandboxctl init {d}")
    migrate_proxy(configuration, d)
    plan = check_ownership(configuration, d)
    if plan.runtime is not None:
        stop_old_identity(configuration, d)
    migrate_ownership(plan, configuration, d)
    if compose(configuration, d, "up", "-d", interactive_io=True) != 0:
        raise CliError(
            f"docker compose up failed; see above. Retry with: cd {shlex.quote(str(d))} && docker compose up -d"
        )
    deadline = time.time() + timeout
    while time.time() < deadline:
        r = compose(configuration, d, "ps", "--format", "{{.Service}} {{.Health}}", "sandbox")
        if "healthy" in r.stdout.split() and "unhealthy" not in r.stdout:
            out("The sandbox is up.")
            repair_proxy_certificate(configuration, d)
            return True
        time.sleep(3)
    out(f"The sandbox did not report healthy within {timeout} s: see `docker compose logs sandbox`.")
    return False


BROKEN_CERTIFICATE = re.compile(r"/etc/letsencrypt/live/([A-Za-z0-9._-]+)/privkey\.pem.*key values mismatch")


def broken_certificate(configuration: Configuration, d: Path) -> str | None:
    """Name the certificate the proxy keeps restarting on, when its key no longer matches it.

    Args:
        configuration: the program's settings.
        d: the deployment directory.

    Returns:
        The certificate's folder name under /etc/letsencrypt/live, or None when the proxy is not stuck on it.
    """
    for unused_attempt in range(5):  # the proxy fails a few seconds after the sandbox is healthy
        state = compose(configuration, d, "ps", "--all", "--format", "{{.State}}", "proxy").stdout.strip()
        if state == "restarting":
            found = BROKEN_CERTIFICATE.search(compose(configuration, d, "logs", "--tail", "40", "proxy").stdout)
            return found.group(1) if found else None
        time.sleep(2)
    return None


def repair_proxy_certificate(configuration: Configuration, d: Path) -> None:
    """Make the proxy issue its certificate again when an abrupt shutdown left its key and certificate apart.

    Args:
        configuration: the program's settings.
        d: the deployment directory.
    """
    name = broken_certificate(configuration, d)
    if name is None:
        return
    env = read_env(deployment_from_dir(str(d)))
    if env.get("NGINX_USE_LOCAL_CA") != "1":
        out(
            f"The proxy cannot load its certificate {name} (key and certificate do not match): "
            f"see `sandboxctl logs {shlex.quote(str(d))} proxy`."
        )
        return
    out(f"The proxy's certificate {name} no longer matches its key (an abrupt shutdown?): making it again...")
    compose(configuration, d, "stop", "proxy")
    compose(
        configuration,
        d,
        "run",
        "--rm",
        "--no-deps",
        "--entrypoint",
        "rm",
        "proxy",
        "-rf",
        f"/etc/letsencrypt/live/{name}",
    )
    compose(configuration, d, "up", "-d", "proxy")
    out("Done: the same local CA signs it, so clients keep trusting it.")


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


def stop_old_identity(configuration: Configuration, d: Path) -> None:
    """Stop services and workers using the previous runtime identity."""
    stopped = compose(configuration, d, "stop", "sandbox", "monitor", "launcher")
    if stopped.returncode != 0:
        raise CliError(f"cannot stop the old sandbox in {d}: {stopped.stderr.strip()}")
    workers = worker_containers(configuration, read_env(deployment_from_dir(str(d))))
    if workers and engine_capture(discover_engine(configuration), "rm", "-f", *workers).returncode != 0:
        raise CliError(f"cannot stop workers using the old identity in {d}")


def cmd_start(configuration: Configuration, args: DirectoryOptions) -> int:
    """Start the deployment."""
    deployment = deployment_from_dir(args.dir)
    d = deployment.path
    if not start(configuration, d):
        return 1
    out(
        f"Reach it at {base_url(read_env(deployment))}/mcp   (key: sandboxctl key {shlex.quote(args.dir)} list --show;   "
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
        if migrate_proxy(configuration, d):
            return 0 if start(configuration, d) else 1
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
    engine_capture(discover_engine(configuration), "image", "rm", f"{name}-nginx")
    remove_directory(configuration, d, env.get("SANDBOX_IMAGE", ""))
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
