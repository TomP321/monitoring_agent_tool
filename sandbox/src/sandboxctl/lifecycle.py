from __future__ import annotations

import shlex
import shutil
import time
from pathlib import Path

from .common import CliError, ask, interactive, out
from .connect import base_url
from .deployment import Deployment
from .engine import Engine, compose
from .images import IMAGE_TAG, PUBLIC_IMAGE, PUBLIC_REPO, pick_image
from .options import DirectoryOptions, LogsOptions, RemoveOptions, UpgradeOptions


def start(d: Path, timeout: int = 300) -> bool:
    """docker compose up -d (pulls the image the first time), then wait for the desktop session."""
    out("Starting the sandbox (the first time the image is downloaded: a few minutes)...")
    if compose(d, "up", "-d", interactive_io=True) != 0:
        raise CliError(
            f"docker compose up failed; see above. Retry with: cd {shlex.quote(str(d))} && docker compose up -d"
        )
    deadline = time.time() + timeout
    while time.time() < deadline:
        r = compose(d, "ps", "--format", "{{.Service}} {{.Health}}", "sandbox")
        if "healthy" in r.stdout.split() and "unhealthy" not in r.stdout:
            out("The sandbox is up.")
            return True
        time.sleep(3)
    out(f"The sandbox did not report healthy within {timeout} s: see `docker compose logs sandbox`.")
    return False


def show_status(d: Path) -> None:
    r = compose(d, "exec", "-T", "sandbox", "sandbox-run", "sandbox-accounts", "status")
    if r.returncode == 0:
        out("\nAccounts in the sandbox:\n" + "\n".join("  " + line for line in r.stdout.strip().splitlines()))


def worker_containers(env: dict[str, str]) -> list[str]:
    """The containers of tasks and MCP sessions: started by the launcher, so `docker compose` does not see them."""
    name = env.get("SANDBOX_NAME", "sandbox")
    return Engine.discover().capture("ps", "-aq", "--filter", f"label=sandbox.worker.project={name}").stdout.split()


def cmd_start(args: DirectoryOptions) -> int:
    deployment = Deployment.from_dir(args.dir)
    d = deployment.path
    env = deployment.env()
    if not start(d):
        return 1
    out(
        f"Reach it at {base_url(env)}/mcp   (key: sandboxctl key {shlex.quote(args.dir)} list --show;   "
        f"check it: sandboxctl test {shlex.quote(args.dir)})"
    )
    return 0


def cmd_stop(args: DirectoryOptions) -> int:
    deployment = Deployment.from_dir(args.dir)
    d = deployment.path
    env = deployment.env()
    workers = worker_containers(env)
    if workers:
        out(f"Stopping {len(workers)} container(s) of tasks and sessions...")
        Engine.discover().capture("rm", "-f", *workers)
    if compose(d, "down", interactive_io=True) != 0:
        raise CliError("docker compose down failed; see above")
    nets = (
        Engine.discover()
        .capture(
            "network",
            "ls",
            "-q",
            "--filter",  # the launcher's: it makes them again
            f"label=sandbox.worker.project={env.get('SANDBOX_NAME', 'sandbox')}",
        )
        .stdout.split()
    )
    if nets:
        Engine.discover().capture("network", "rm", *nets)
    out(
        f"Stopped. Files, logins, keys and records are kept; start it again with: sandboxctl start {shlex.quote(args.dir)}"
    )
    return 0


def cmd_upgrade(args: UpgradeOptions) -> int:
    """Move a deployment to the images of this sandboxctl's release (or to --image), keeping its kind."""
    deployment = Deployment.from_dir(args.dir)
    d = deployment.path
    env = deployment.env()
    old = env.get("SANDBOX_IMAGE", "")
    tag = old.rpartition(":")[2]
    m = IMAGE_TAG.fullmatch(tag)
    new = args.image or (
        pick_image(PUBLIC_IMAGE, m.group("kind") == "cuda", bool(m.group("headless")))
        if m and old.startswith(PUBLIC_REPO + ":")
        else None
    )
    if not new:
        raise CliError(f"{old} is not one of the published images: say which one to move to with --image")
    pinned = IMAGE_TAG.fullmatch(new.rpartition(":")[2])
    if new == old and pinned and pinned.group("version"):  # a release never changes: nothing to pull
        out(f"Already on {old}.")
        return 0
    out(f"{old} -> {new}")
    if Engine.discover().call("pull", new) != 0:
        raise CliError(f"could not pull {new}")
    deployment.edit_env({"SANDBOX_IMAGE": new})
    workers = worker_containers(env)  # they run the old image: the launcher starts new ones
    if workers:
        Engine.discover().capture("rm", "-f", *workers)
    return 0 if start(d) else 1


def cmd_remove(args: RemoveOptions) -> int:
    deployment = Deployment.from_dir(args.dir)
    d = deployment.path
    env = deployment.env()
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
    workers = worker_containers(env)
    if workers:
        Engine.discover().capture("rm", "-f", *workers)
    if compose(d, "down", "-v", "--remove-orphans", interactive_io=True) != 0:
        raise CliError("docker compose down failed; see above. Nothing else was removed.")
    nets = (
        Engine.discover()
        .capture("network", "ls", "-q", "--filter", f"label=sandbox.worker.project={name}")
        .stdout.split()
    )
    if nets:
        Engine.discover().capture("network", "rm", *nets)
    shutil.rmtree(d)
    out(f"Sandbox '{name}' removed: containers, volumes and {d}.")
    return 0


def cmd_logs(args: LogsOptions) -> int:
    deployment = Deployment.from_dir(args.dir)
    d = deployment.path
    deployment.env()
    return compose(
        d, "logs", "--tail", str(args.tail), *(["-f"] if args.follow else []), *args.service, interactive_io=True
    )


def cmd_status(args: DirectoryOptions) -> int:
    deployment = Deployment.from_dir(args.dir)
    d = deployment.path
    env = deployment.env()
    out(
        f"Sandbox {env.get('SANDBOX_NAME', 'sandbox')} in {d}\n  image {env.get('SANDBOX_IMAGE', '?')}\n  address {base_url(env)}/mcp"
    )
    r = compose(d, "ps", "-a", "--format", "{{.Service}}\t{{.State}}\t{{.Health}}")
    rows = [line.split("\t") for line in r.stdout.strip().splitlines() if line.strip()]
    if not rows:
        out(f"  not running: start it with `sandboxctl start {shlex.quote(args.dir)}`")
        return 1
    for row in rows:
        service, state, health = ([*row, "", ""])[:3]
        out(f"  {service:<9} {state}" + (f" ({health})" if health else ""))
    out(f"  {len(worker_containers(env))} container(s) of tasks and sessions")
    if any(row[0] == "sandbox" and row[1] == "running" for row in rows):
        show_status(d)
    return 0 if all(row[1] == "running" for row in rows) else 1
