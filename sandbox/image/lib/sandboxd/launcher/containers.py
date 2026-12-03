import contextlib
import json
from typing import cast

from ..common import Document, size
from .context import Context, say
from .docker import DockerError
from .models import Worker

HOME_IN = "/home/agent"


class Containers(Context):
    def ensure_network(self) -> None:
        """The tasks' own network: out to the internet, not to the sandbox's services (another bridge), and with
        no traffic between the containers on it."""
        try:
            self.docker("GET", f"/networks/{self.config.network}")
        except DockerError as e:
            if e.status != 404:
                raise
            self.docker(
                "POST",
                "/networks/create",
                {
                    "Name": self.config.network,
                    "Driver": "bridge",  # tasks do not see each other
                    "Options": {"com.docker.network.bridge.enable_icc": "false"},
                    "Labels": {"sandbox.worker.project": self.config.project},
                },
            )
            say(f"network {self.config.network} created")

    @staticmethod
    def is_session(wid: str) -> bool:
        return wid.startswith("s-")

    def name_of(self, wid: str) -> str:
        """t-20261201-002731-fd9b -> <project>-task-20261201-002731-fd9b; s-<uuid> -> <project>-session-<12 hex>"""
        if self.is_session(wid):
            return f"{self.config.project}-session-{wid[2:].replace('-', '')[:12]}"
        return f"{self.config.project}-task-{wid[2:]}"

    def session_network(self, wid: str) -> str:
        return f"{self.config.project}_s-{wid[2:].replace('-', '')[:12]}"

    def main_container(self) -> str | None:
        from urllib.parse import quote

        found = cast(
            list[Document] | None,
            self.docker(
                "GET",
                "/containers/json?filters="
                + quote(
                    json.dumps(
                        {
                            "label": [
                                f"com.docker.compose.project={self.config.project}",
                                f"com.docker.compose.service={self.config.main_service}",
                            ]
                        }
                    )
                ),
            ),
        )
        return found[0]["Id"] if found else None

    def inspect(self, tid: str) -> Document | None:
        try:
            return cast(Document | None, self.docker("GET", f"/containers/{self.name_of(tid)}/json"))
        except DockerError as e:
            if e.status == 404:
                return None
            raise

    def workers(self) -> dict[str | None, Worker]:
        from urllib.parse import quote

        found = cast(
            list[Document] | None,
            self.docker(
                "GET",
                "/containers/json?all=1&filters="
                + quote(json.dumps({"label": [f"sandbox.worker.project={self.config.project}"]})),
            ),
        )
        return {w.task: w for c in found or [] if c.get("Labels") for w in (Worker.read(c),)}

    @staticmethod
    def gpu_request(gpu: str) -> list[Document]:
        """The DeviceRequests that give a worker the graphics card: a CDI name (vendor/class=device) as it is,
        anything else means every NVIDIA card through the NVIDIA runtime."""
        if "/" in gpu and "=" in gpu:
            return [{"Driver": "cdi", "DeviceIDs": [gpu]}]
        return [{"Driver": "nvidia", "Count": -1, "Capabilities": [["gpu"]]}]

    def create(self, tid: str, key: str | None = None) -> None:
        env = list(self.config.pass_env)
        mounts = [
            {
                "Type": "volume",
                "Source": self.config.workers_volume,
                "Target": HOME_IN,
                "VolumeOptions": {"Subpath": tid},
            }
        ]
        if self.is_session(tid):  # its own gateway, opened by its own key, for the sandbox's gateway
            env += [
                f"SANDBOX_NAME={self.name_of(tid)}",
                "SANDBOX_MCP_LISTEN=0.0.0.0:8765",
                f"PCCTL_GATEWAY_KEY=session:{key}",
                f"SANDBOX_WORKER={tid}",
            ]
            health = ["CMD-SHELL", "curl -fsS http://127.0.0.1:8765/healthz >/dev/null"]
        else:
            env += [f"SANDBOX_NAME={self.name_of(tid)}", "SANDBOX_MCP_LISTEN=", f"SANDBOX_WORKER={tid}"]
            mounts.append(
                {
                    "Type": "volume",
                    "Source": self.config.tasks_volume,
                    "Target": f"{HOME_IN}/work/tasks/{tid}",
                    "VolumeOptions": {"Subpath": tid},
                }
            )
            health = ["CMD-SHELL", "test -S /run/user/1000/pcctl/daemon.sock"]
        host: Document = {
            "Mounts": mounts,
            "Tmpfs": {"/run/user/1000": "uid=1000,gid=1000,mode=0700", "/tmp": "mode=1777"},
            "ShmSize": size(self.config.shm),
            "NetworkMode": self.session_network(tid) if self.is_session(tid) else self.config.network,
            "RestartPolicy": {"Name": "no"},
            "Init": False,
        }
        if self.config.cpus > 0:
            host["NanoCpus"] = int(self.config.cpus * 1e9)
        if size(self.config.memory):
            host["Memory"] = size(self.config.memory)
        if self.config.runtime:  # a sandboxed runtime: the containers do not share the host's kernel
            host["Runtime"] = self.config.runtime
        if self.config.gpu:
            host["DeviceRequests"] = self.gpu_request(self.config.gpu)
            env += ["NVIDIA_VISIBLE_DEVICES=all", "NVIDIA_DRIVER_CAPABILITIES=all"]
        body = {
            "Image": self.config.image,
            "Hostname": (f"session-{tid[2:6]}" if self.is_session(tid) else f"task-{tid[-4:]}"),
            "Env": env,
            "User": "agent",
            "Labels": {"sandbox.worker.project": self.config.project, "sandbox.worker.task": tid},
            "Healthcheck": {"Test": health, "Interval": 30 * 10**9, "Timeout": 5 * 10**9, "StartPeriod": 120 * 10**9},
            "HostConfig": host,
        }
        self.docker("POST", f"/containers/create?name={self.name_of(tid)}", body)

    def exec_in(
        self, tid: str, argv: list[str], detach: bool = True, timeout: float = 30
    ) -> tuple[str, Document | None]:
        ex = cast(
            Document,
            self.docker(
                "POST",
                f"/containers/{self.name_of(tid)}/exec",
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
            self.docker("POST", f"/exec/{ex['Id']}/start", {"Detach": True})
            return ex["Id"], None
        self.docker("POST", f"/exec/{ex['Id']}/start", {"Detach": False}, timeout=timeout, raw=True)
        return ex["Id"], cast(Document | None, self.docker("GET", f"/exec/{ex['Id']}/json"))

    def ready(self, tid: str) -> bool | Document | None:
        test = (
            ["curl", "-fsS", "-o", "/dev/null", "http://127.0.0.1:8765/healthz"]
            if self.is_session(tid)
            else ["test", "-S", "/run/user/1000/pcctl/daemon.sock"]
        )
        try:
            _id, info = self.exec_in(tid, test, detach=False, timeout=10)
            return cast(bool | Document | None, info and info.get("ExitCode") == 0)
        except DockerError:
            return False

    def ensure_session_network(self, wid: str) -> None:
        """A network for this session's container alone, joined by the sandbox's gateway, which talks to it."""
        net = self.session_network(wid)
        try:
            self.docker("GET", f"/networks/{net}")
        except DockerError as e:
            if e.status != 404:
                raise
            self.docker(
                "POST",
                "/networks/create",
                {
                    "Name": net,
                    "Driver": "bridge",
                    "Labels": {"sandbox.worker.project": self.config.project, "sandbox.worker.task": wid},
                },
            )
        main = self.main_container()
        if main:
            try:
                self.docker("POST", f"/networks/{net}/connect", {"Container": main})
            except DockerError as e:
                if e.status not in (403, 409) and "already exists" not in str(e):
                    raise

    def drop_session_network(self, wid: str) -> None:
        net = self.session_network(wid)
        main = self.main_container()
        try:
            if main:
                self.docker("POST", f"/networks/{net}/disconnect", {"Container": main, "Force": True})
        except DockerError:
            pass
        with contextlib.suppress(DockerError):
            self.docker("DELETE", f"/networks/{net}")

    def sweep_networks(self) -> None:
        """Session networks left without their container (a start that failed, a crash) are removed."""
        from urllib.parse import quote

        nets = cast(
            list[Document] | None,
            self.docker(
                "GET",
                "/networks?filters=" + quote(json.dumps({"label": [f"sandbox.worker.project={self.config.project}"]})),
            ),
        )
        alive = set(self.workers())
        for n in nets or []:
            wid = (n.get("Labels") or {}).get("sandbox.worker.task")
            if wid and self.is_session(wid) and wid not in alive and self.running.get(wid) is None:
                self.drop_session_network(wid)
                say(f"network {n.get('Name')} removed: its session container is gone")
