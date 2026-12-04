"""Container and network operations."""

import contextlib
import json
from typing import cast

from ..common import Document, size
from .context import Launcher, say
from .docker import DockerError
from .models import Worker

HOME_IN = "/home/agent"


def ensure_network(state: Launcher) -> None:
    """Ensure the worker network exists."""
    try:
        state.docker("GET", f"/networks/{state.config.network}")
    except DockerError as e:
        if e.status != 404:
            raise
        state.docker(
            "POST",
            "/networks/create",
            {
                "Name": state.config.network,
                "Driver": "bridge",
                "Options": {"com.docker.network.bridge.enable_icc": "false"},
                "Labels": {"sandbox.worker.project": state.config.project},
            },
        )
        say(f"network {state.config.network} created")


def is_session(wid: str) -> bool:
    """Check whether the worker belongs to an MCP session."""
    return wid.startswith("s-")


def name_of(state: Launcher, wid: str) -> str:
    """Return the worker container name."""
    if is_session(wid):
        return f"{state.config.project}-session-{wid[2:].replace('-', '')[:12]}"
    return f"{state.config.project}-task-{wid[2:]}"


def session_network(state: Launcher, wid: str) -> str:
    """Return the session network name."""
    return f"{state.config.project}_s-{wid[2:].replace('-', '')[:12]}"


def main_container(state: Launcher) -> str | None:
    """Find the main sandbox container."""
    from urllib.parse import quote

    found = cast(
        list[Document] | None,
        state.docker(
            "GET",
            "/containers/json?filters="
            + quote(
                json.dumps(
                    {
                        "label": [
                            f"com.docker.compose.project={state.config.project}",
                            f"com.docker.compose.service={state.config.main_service}",
                        ]
                    }
                )
            ),
        ),
    )
    return found[0]["Id"] if found else None


def inspect(state: Launcher, tid: str) -> Document | None:
    """Inspect a worker container if present."""
    try:
        return cast(Document | None, state.docker("GET", f"/containers/{name_of(state, tid)}/json"))
    except DockerError as e:
        if e.status == 404:
            return None
        raise


def workers(state: Launcher) -> dict[str | None, Worker]:
    """List the project worker containers."""
    from urllib.parse import quote

    found = cast(
        list[Document] | None,
        state.docker(
            "GET",
            "/containers/json?all=1&filters="
            + quote(json.dumps({"label": [f"sandbox.worker.project={state.config.project}"]})),
        ),
    )
    return {w.task: w for c in found or [] if c.get("Labels") for w in (Worker.read(c),)}


def gpu_request(gpu: str) -> list[Document]:
    """Build the requested graphics device configuration."""
    if "/" in gpu and "=" in gpu:
        return [{"Driver": "cdi", "DeviceIDs": [gpu]}]
    return [{"Driver": "nvidia", "Count": -1, "Capabilities": [["gpu"]]}]


def create(state: Launcher, tid: str, key: str | None = None) -> None:
    """Create the worker container."""
    runtime = f"/run/user/{state.config.uid}"
    env = list(state.config.pass_env)
    mounts = [
        {
            "Type": "volume",
            "Source": state.config.workers_volume,
            "Target": HOME_IN,
            "VolumeOptions": {"Subpath": tid},
        }
    ]
    if is_session(tid):
        env += [
            f"SANDBOX_NAME={name_of(state, tid)}",
            "SANDBOX_MCP_LISTEN=0.0.0.0:8765",
            f"PCCTL_GATEWAY_KEY=session:{key}",
            f"SANDBOX_WORKER={tid}",
        ]
        health = ["CMD-SHELL", "curl -fsS http://127.0.0.1:8765/healthz >/dev/null"]
    else:
        env += [f"SANDBOX_NAME={name_of(state, tid)}", "SANDBOX_MCP_LISTEN=", f"SANDBOX_WORKER={tid}"]
        mounts.append(
            {
                "Type": "volume",
                "Source": state.config.tasks_volume,
                "Target": f"{HOME_IN}/work/tasks/{tid}",
                "VolumeOptions": {"Subpath": tid},
            }
        )
        health = ["CMD-SHELL", f"test -S {runtime}/pcctl/daemon.sock"]
    host: Document = {
        "Mounts": mounts,
        "Tmpfs": {runtime: f"uid={state.config.uid},gid={state.config.gid},mode=0700", "/tmp": "mode=1777"},
        "ShmSize": size(state.config.shm),
        "NetworkMode": session_network(state, tid) if is_session(tid) else state.config.network,
        "RestartPolicy": {"Name": "no"},
        "Init": False,
    }
    if state.config.cpus > 0:
        host["NanoCpus"] = int(state.config.cpus * 1e9)
    if size(state.config.memory):
        host["Memory"] = size(state.config.memory)
    if state.config.runtime:
        host["Runtime"] = state.config.runtime
    if state.config.gpu:
        host["DeviceRequests"] = gpu_request(state.config.gpu)
        env += ["NVIDIA_VISIBLE_DEVICES=all", "NVIDIA_DRIVER_CAPABILITIES=all"]
    body = {
        "Image": state.config.image,
        "Hostname": (f"session-{tid[2:6]}" if is_session(tid) else f"task-{tid[-4:]}"),
        "Env": env,
        "User": "agent",
        "Labels": {"sandbox.worker.project": state.config.project, "sandbox.worker.task": tid},
        "Healthcheck": {"Test": health, "Interval": 30 * 10**9, "Timeout": 5 * 10**9, "StartPeriod": 120 * 10**9},
        "HostConfig": host,
    }
    state.docker("POST", f"/containers/create?name={name_of(state, tid)}", body)


def exec_in(
    state: Launcher, tid: str, argv: list[str], *, detach: bool = True, timeout: float = 30
) -> tuple[str, Document | None]:
    """Execute a command inside a worker.

    Args:
        detach: Start in the background without inspecting the exit status.

    Returns:
        Execution identifier and, for a synchronous command, its inspection record.
    """
    ex = cast(
        Document,
        state.docker(
            "POST",
            f"/containers/{name_of(state, tid)}/exec",
            {
                "Cmd": argv,
                "User": "agent",
                "AttachStdout": not detach,
                "AttachStderr": not detach,
                "WorkingDir": HOME_IN,
            },
        ),
    )
    if detach:
        state.docker("POST", f"/exec/{ex['Id']}/start", {"Detach": True})
        return ex["Id"], None
    state.docker("POST", f"/exec/{ex['Id']}/start", {"Detach": False}, timeout=timeout, raw=True)
    return ex["Id"], cast(Document | None, state.docker("GET", f"/exec/{ex['Id']}/json"))


def ready(state: Launcher, tid: str) -> bool | Document | None:
    """Check worker readiness."""
    test = (
        ["curl", "-fsS", "-o", "/dev/null", "http://127.0.0.1:8765/healthz"]
        if is_session(tid)
        else ["test", "-S", f"/run/user/{state.config.uid}/pcctl/daemon.sock"]
    )
    try:
        unused_exec_id, execution = exec_in(state, tid, test, detach=False, timeout=10)
        return cast(bool | Document | None, execution and execution.get("ExitCode") == 0)
    except DockerError:
        return False


def ensure_session_network(state: Launcher, wid: str) -> None:
    """Ensure the session network exists."""
    net = session_network(state, wid)
    try:
        state.docker("GET", f"/networks/{net}")
    except DockerError as e:
        if e.status != 404:
            raise
        state.docker(
            "POST",
            "/networks/create",
            {
                "Name": net,
                "Driver": "bridge",
                "Labels": {"sandbox.worker.project": state.config.project, "sandbox.worker.task": wid},
            },
        )
    main = main_container(state)
    if main:
        try:
            state.docker("POST", f"/networks/{net}/connect", {"Container": main})
        except DockerError as e:
            if e.status not in (403, 409) and "already exists" not in str(e):
                raise


def drop_session_network(state: Launcher, wid: str) -> None:
    """Remove the session network."""
    net = session_network(state, wid)
    main = main_container(state)
    try:
        if main:
            state.docker("POST", f"/networks/{net}/disconnect", {"Container": main, "Force": True})
    except DockerError:
        pass
    with contextlib.suppress(DockerError):
        state.docker("DELETE", f"/networks/{net}")


def sweep_networks(state: Launcher) -> None:
    """Remove session networks without containers."""
    from urllib.parse import quote

    nets = cast(
        list[Document] | None,
        state.docker(
            "GET",
            "/networks?filters=" + quote(json.dumps({"label": [f"sandbox.worker.project={state.config.project}"]})),
        ),
    )
    alive = set(workers(state))
    for n in nets or []:
        wid = (n.get("Labels") or {}).get("sandbox.worker.task")
        if wid and is_session(wid) and wid not in alive and state.running.get(wid) is None:
            drop_session_network(state, wid)
            say(f"network {n.get('Name')} removed: its session container is gone")
