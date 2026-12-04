"""One container per task: what the launcher asks Docker for, and how it keeps the logins in step."""

import sys
from dataclasses import replace
import json
import os
import shutil
import tempfile
import unittest
from io import BytesIO
from unittest.mock import patch
from urllib.parse import unquote, urlsplit

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "sandbox/image/lib"))
from sandboxd.launcher import Config, Launcher
from sandboxd.launcher.containers import gpu_request, inspect, sweep_networks
from sandboxd.launcher.context import WorkerState
from sandboxd.launcher.logins import sync_logins
from sandboxd.launcher.workers import run_turn, start_session, stop


class FakeDocker:
    """Just enough of the Docker Engine API: containers created, started, listed; exec always succeeds."""

    state = None

    def reply(self, code, doc=None):
        self.status = code
        self.response = json.dumps(doc).encode() if doc is not None else b""

    def body(self):
        return json.loads(self.request_body) if self.request_body else None

    def do_GET(self):
        st, path = self.state, unquote(urlsplit(self.path).path)[len("/v1.45") :]
        if path == "/containers/json" and "com.docker.compose.service" in unquote(self.path):
            return self.reply(200, [{"Id": "main-container"}])
        if path == "/containers/json":
            return self.reply(
                200,
                [
                    {
                        "Labels": {"sandbox.worker.project": "sbx", "sandbox.worker.task": t},
                        "State": "running" if c["running"] else "exited",
                        "Status": "",
                        "Names": ["/" + n],
                    }
                    for n, (t, c) in st["containers"].items()
                ],
            )
        if path.startswith("/containers/") and path.endswith("/json"):
            name = path.split("/")[2]
            if name not in st["containers"]:
                return self.reply(404, {"message": "no such container"})
            c = st["containers"][name][1]
            return self.reply(
                200, {"State": {"Running": c["running"], "Status": "running" if c["running"] else "exited"}}
            )
        if path.startswith("/exec/"):
            return self.reply(200, {"Running": False, "ExitCode": 0})
        if path == "/networks":
            return self.reply(
                200,
                [
                    {
                        "Name": "sbx_s-cc136373d463",
                        "Labels": {
                            "sandbox.worker.project": "sbx",
                            "sandbox.worker.task": "s-cc136373-d463-4ebf-b05a-0d1426fce718",
                        },
                    }
                ],
            )
        if path.startswith("/networks/"):
            name = path.split("/")[2]
            if "_s-" in name and not any(n[1] and n[1].get("Name") == name for n in self.state["networks"]):
                return self.reply(404, {"message": "no such network"})
            return self.reply(200, {"Name": name})
        if path == "/version":
            return self.reply(200, {"Version": "29", "ApiVersion": "1.52"})
        self.reply(404, {"message": path})

    def do_POST(self):
        st, url = self.state, urlsplit(self.path)
        path, body = unquote(url.path)[len("/v1.45") :], self.body()
        if path == "/containers/create":
            name = url.query.split("=", 1)[1]
            st["containers"][name] = (body["Labels"]["sandbox.worker.task"], {"running": False, "body": body})
            st["created"].append(body)
            return self.reply(201, {"Id": name})
        if path.endswith("/start") and path.startswith("/containers/"):
            st["containers"][path.split("/")[2]][1]["running"] = True
            return self.reply(204)
        if path.endswith("/exec"):
            st["execs"].append(body["Cmd"])
            return self.reply(201, {"Id": "x%d" % len(st["execs"])})
        if path.startswith("/exec/"):
            if body and body.get("Detach") is False:  # a command's output: a binary stream, not JSON
                data = b"\x02\x00\x00\x00\x00\x00\x00\x08curl: (7"
                self.status = 200
                self.response = b""
                return self.wfile.write(data)
            return self.reply(200, {})
        if path.startswith("/networks/"):
            st["networks"].append((path, body))
            return self.reply(201 if path.endswith("/create") else 200, {})
        self.reply(404, {"message": path})


def _delete(self):
    path = unquote(urlsplit(self.path).path)[len("/v1.45") :]
    if path.startswith("/containers/"):
        self.state["containers"].pop(path.split("/")[2], None)
    else:
        self.state["networks"].append((path, "DELETE"))
    self.reply(204)


FakeDocker.do_DELETE = _delete


class FakeConnection:
    """An in-memory HTTP transport: DockerClient still serializes every actual request."""

    def __init__(self, path, timeout=60):
        self.path = path

    def request(self, method, path, data, headers):
        FakeDocker.state.setdefault("requests", []).append([method, path, data.decode() if data else None, headers])
        self.handler = FakeDocker()
        self.handler.path = path
        self.handler.request_body = data
        self.handler.wfile = BytesIO()
        getattr(self.handler, "do_" + method)()
        self.status = self.handler.status

    def getresponse(self):
        return self

    def read(self):
        return self.handler.response or self.handler.wfile.getvalue()

    def close(self):
        pass


class LauncherTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        sock = os.path.join(self.tmp, "docker.sock")
        FakeDocker.state = self.state = {"containers": {}, "created": [], "execs": [], "networks": []}
        transport = patch("sandboxd.launcher.docker.UnixConnection", FakeConnection)
        transport.start()
        self.addCleanup(transport.stop)
        self.tasks, self.workers, self.home = (os.path.join(self.tmp, n) for n in ("tasks", "workers", "home"))
        for d in (self.tasks, self.workers, os.path.join(self.home, ".claude"), os.path.join(self.home, ".codex")):
            os.makedirs(d)
        json.dump(
            {"oauthAccount": {"emailAddress": "a@b"}, "userID": "u", "projects": {"/home/agent/work/tasks/t-1": {}}},
            open(os.path.join(self.home, ".claude.json"), "w"),
        )
        json.dump(
            {"claudeAiOauth": {"expiresAt": 100, "refreshToken": "old"}},
            open(os.path.join(self.home, ".claude", ".credentials.json"), "w"),
        )
        json.dump(
            {"tokens": {"refresh_token": "r"}, "last_refresh": "2026-11-30T16:22:00Z"},
            open(os.path.join(self.home, ".codex", "auth.json"), "w"),
        )
        env = dict(
            DOCKER_SOCKET=sock,
            SANDBOX_PROJECT="sbx",
            SANDBOX_IMAGE="img:cpu",
            SANDBOX_LAUNCHER_TASKS=self.tasks,
            SANDBOX_LAUNCHER_WORKERS=self.workers,
            SANDBOX_LAUNCHER_HOME=self.home,
            SANDBOX_MAX_WORKERS="2",
            SANDBOX_WORKER_MEMORY="6g",
            SANDBOX_WORKER_CPUS="4",
            TZ="Europe/Rome",
            CLAUDE_CODE_OAUTH_TOKEN="",
            SANDBOX_AUTONOMOUS="1",
        )
        self.m = Launcher(
            replace(Config.from_env({**os.environ, **env}), uid=os.getuid(), gid=os.getgid(), start_timeout=5)
        )

    def task(self, tid):
        os.makedirs(os.path.join(self.tasks, tid))
        open(os.path.join(self.tasks, tid, "turn-1.prompt"), "w").write("hi")

    def test_runtime_paths_follow_configured_uid_and_gid(self):
        from sandboxd.launcher.containers import create, ready

        state = Launcher(replace(self.m.config, uid=12345, gid=12346))
        tid = "t-20261201-002731-fd9b"
        create(state, tid)
        body = self.state["created"][-1]
        self.assertEqual(
            body["HostConfig"]["Tmpfs"], {"/run/user/12345": "uid=12345,gid=12346,mode=0700", "/tmp": "mode=1777"}
        )
        self.assertEqual(body["Healthcheck"]["Test"], ["CMD-SHELL", "test -S /run/user/12345/pcctl/daemon.sock"])
        self.assertTrue(ready(state, tid))
        self.assertEqual(self.state["execs"][-1], ["test", "-S", "/run/user/12345/pcctl/daemon.sock"])
        create(state, "s-aa136373-d463-4ebf-b05a-0d1426fce718", "key")
        self.assertEqual(self.state["created"][-1]["HostConfig"]["Tmpfs"], body["HostConfig"]["Tmpfs"])

    def test_old_worker_home_gets_its_contents_back(self):
        from pathlib import Path
        from sandboxd.launcher.logins import prepare_home

        tid = "t-20261201-002731-fd9b"
        home = Path(self.workers) / tid
        home.mkdir()
        existing = home / "existing"
        existing.write_text("keep me")
        alias = home / "link"
        alias.symlink_to(existing)
        state = Launcher(replace(self.m.config, uid=os.getuid() + 1, gid=os.getgid() + 1))
        with patch("sandboxd.launcher.logins.os.chown") as chown:
            prepare_home(state, tid)
        chown.assert_any_call(existing, state.config.uid, state.config.gid, follow_symlinks=False)
        chown.assert_any_call(alias, state.config.uid, state.config.gid, follow_symlinks=False)
        self.assertEqual(existing.read_text(), "keep me")

    def test_worker_is_marked_starting_before_creation(self):
        from sandboxd.launcher.containers import create

        tid = "t-20261201-002731-fd9b"
        self.task(tid)

        def check_phase(state, worker_id, key):
            self.assertIs(state.running[worker_id], WorkerState.STARTING)
            create(state, worker_id, key)

        with patch("sandboxd.launcher.workers.create", side_effect=check_phase):
            run_turn(self.m, tid, 1)
        self.assertIs(self.m.running[tid], WorkerState.RUNNING)

    def test_a_task_gets_its_own_container_home_and_task_folder(self):
        tid = "t-20261201-002731-fd9b"
        self.task(tid)
        answer = run_turn(self.m, tid, 1)
        self.assertEqual(answer["container"], "sbx-task-20261201-002731-fd9b")
        body = self.state["created"][0]
        mounts = {m["Target"]: m for m in body["HostConfig"]["Mounts"]}
        self.assertEqual(mounts["/home/agent"]["Source"], "sbx_workers")
        self.assertEqual(mounts["/home/agent"]["VolumeOptions"]["Subpath"], tid)
        self.assertEqual(mounts[f"/home/agent/work/tasks/{tid}"]["Source"], "sbx_tasks")
        self.assertEqual(mounts[f"/home/agent/work/tasks/{tid}"]["VolumeOptions"]["Subpath"], tid)
        self.assertEqual(len(mounts), 2)  # no Docker socket, no other task, no bind
        self.assertNotIn("Binds", body["HostConfig"])
        self.assertEqual(body["HostConfig"]["NetworkMode"], "sbx_workers")
        self.assertEqual(body["HostConfig"]["Memory"], 6 << 30)
        self.assertEqual(body["HostConfig"]["NanoCpus"], 4 * 10**9)
        self.assertEqual(body["User"], "agent")
        self.assertIn("SANDBOX_MCP_LISTEN=", body["Env"])  # no gateway in a task's container
        self.assertIn("SANDBOX_AUTONOMOUS=1", body["Env"])
        self.assertEqual(
            self.state["execs"][-1], ["sandbox-run", "pcctl", "task-run", f"/home/agent/work/tasks/{tid}", "1"]
        )
        home = os.path.join(self.workers, tid)
        account = json.load(open(os.path.join(home, ".claude.json")))
        self.assertEqual(account["userID"], "u")
        self.assertNotIn("projects", account)  # nothing about the other tasks
        self.assertEqual(
            json.load(open(os.path.join(home, ".claude", ".credentials.json")))["claudeAiOauth"]["expiresAt"], 100
        )
        st = json.load(open(os.path.join(self.workers, ".launcher", tid + ".json")))
        self.assertEqual(st["last_turn"], 1)
        self.assertEqual(st["container"], answer["container"])

    def test_no_graphics_card_unless_asked(self):
        tid = "t-20261201-002731-aaaa"
        self.task(tid)
        run_turn(self.m, tid, 1)
        self.assertNotIn("DeviceRequests", self.state["created"][0]["HostConfig"])

    def test_graphics_card_by_cdi_name_or_nvidia_runtime(self):
        self.m = Launcher(replace(self.m.config, gpu="nvidia.com/gpu=all"))
        tid = "t-20261201-002731-bbbb"
        self.task(tid)
        run_turn(self.m, tid, 1)
        body = self.state["created"][0]
        self.assertEqual(body["HostConfig"]["DeviceRequests"], [{"Driver": "cdi", "DeviceIDs": ["nvidia.com/gpu=all"]}])
        self.assertIn("NVIDIA_DRIVER_CAPABILITIES=all", body["Env"])
        self.assertEqual(gpu_request("nvidia"), [{"Driver": "nvidia", "Count": -1, "Capabilities": [["gpu"]]}])

    def test_a_sandboxed_runtime_when_asked(self):
        tid = "t-20261201-000009-eeee"
        self.task(tid)
        run_turn(self.m, tid, 1)
        self.assertNotIn("Runtime", self.state["created"][-1]["HostConfig"])
        self.m = Launcher(replace(self.m.config, runtime="runsc"))
        other = "t-20261201-000010-ffff"
        self.task(other)
        run_turn(self.m, other, 1)
        self.assertEqual(self.state["created"][-1]["HostConfig"]["Runtime"], "runsc")

    def test_too_many_tasks_at_once_are_refused(self):
        for i, tid in enumerate(("t-20261201-000001-aaaa", "t-20261201-000002-bbbb", "t-20261201-000003-cccc")):
            self.task(tid)
            if i < 2:
                run_turn(self.m, tid, 1)
            else:
                with self.assertRaises(RuntimeError) as e:
                    run_turn(self.m, tid, 1)
                self.assertIn("SANDBOX_MAX_WORKERS=2", str(e.exception))

    def test_at_the_limit_a_task_that_has_answered_makes_room(self):
        a, b, c = "t-20261201-000001-aaaa", "t-20261201-000002-bbbb", "t-20261201-000003-cccc"
        for tid in (a, b):
            self.task(tid)
            run_turn(self.m, tid, 1)
            self.m.running[tid] = WorkerState.RUNNING
        open(os.path.join(self.tasks, a, "turn-1.exit"), "w").write("0")  # a's agent has answered
        self.task(c)
        run_turn(self.m, c, 1)
        self.assertIsNone(inspect(self.m, a))
        self.assertIsNotNone(inspect(self.m, b))  # still working: left alone
        self.assertIsNotNone(inspect(self.m, c))

    def test_bad_requests_are_refused(self):
        with self.assertRaises(ValueError):
            run_turn(self.m, "../../etc", 1)
        with self.assertRaises(ValueError):
            run_turn(self.m, "t-20261201-000001-aaaa", 1)  # no such task: no prompt

    def test_a_renewed_login_reaches_the_sandbox_and_the_other_containers(self):
        a, b = "t-20261201-000001-aaaa", "t-20261201-000002-bbbb"
        for tid in (a, b):
            self.task(tid)
            run_turn(self.m, tid, 1)
        renewed = {"claudeAiOauth": {"expiresAt": 999, "refreshToken": "new"}}
        json.dump(renewed, open(os.path.join(self.workers, a, ".claude", ".credentials.json"), "w"))
        sync_logins(self.m)
        for home in (self.home, os.path.join(self.workers, b)):
            self.assertEqual(json.load(open(os.path.join(home, ".claude", ".credentials.json"))), renewed)


if __name__ == "__main__":
    unittest.main()


class SessionLauncherTest(LauncherTest):
    def test_a_session_gets_a_container_with_its_own_gateway_and_network(self):
        sid = "aa136373-d463-4ebf-b05a-0d1426fce718"
        answer = start_session(self.m, sid)
        self.assertEqual(answer["container"], "sbx-session-aa136373d463")
        self.assertEqual(answer["url"], "http://sbx-session-aa136373d463:8765")
        self.assertGreaterEqual(len(answer["key"]), 24)
        body = self.state["created"][-1]
        self.assertIn(f"PCCTL_GATEWAY_KEY=session:{answer['key']}", body["Env"])
        self.assertIn("SANDBOX_MCP_LISTEN=0.0.0.0:8765", body["Env"])
        mounts = body["HostConfig"]["Mounts"]
        self.assertEqual(
            [(m["Source"], m["Target"], m["VolumeOptions"]["Subpath"]) for m in mounts],
            [("sbx_workers", "/home/agent", "s-" + sid)],
        )  # no task folder, nothing else
        self.assertEqual(body["HostConfig"]["NetworkMode"], "sbx_s-aa136373d463")
        made = [b for p, b in self.state["networks"] if p == "/networks/create"]
        self.assertEqual(made[-1]["Name"], "sbx_s-aa136373d463")
        self.assertIn(("/networks/sbx_s-aa136373d463/connect", {"Container": "main-container"}), self.state["networks"])
        self.assertEqual(start_session(self.m, sid)["key"], answer["key"])  # the same container again
        self.assertEqual(len(self.state["created"]), 1)
        with self.assertRaises(ValueError):
            start_session(self.m, "../x")

    def test_tasks_and_sessions_are_capped_separately(self):
        self.m = Launcher(replace(self.m.config, max_sessions=1))
        start_session(self.m, "aa136373-d463-4ebf-b05a-0d1426fce718")
        tid = "t-20261201-000001-aaaa"
        self.task(tid)
        run_turn(self.m, tid, 1)  # a task still has room
        with self.assertRaises(RuntimeError) as e:
            start_session(self.m, "bb136373-d463-4ebf-b05a-0d1426fce718")
        self.assertIn("SANDBOX_MAX_SESSIONS=1", str(e.exception))


class SweepTest(LauncherTest):
    def test_a_session_network_without_its_container_is_removed(self):
        sweep_networks(self.m)
        self.assertIn(
            ("/networks/sbx_s-cc136373d463/disconnect", {"Container": "main-container", "Force": True}),
            self.state["networks"],
        )


def contract_environment(root):
    task = "t-20261201-002731-fd9b"
    for folder in ("tasks", "workers", "home"):
        (root / folder).mkdir()
    (root / "tasks" / task).mkdir()
    (root / "tasks" / task / "turn-1.prompt").write_text("fixture prompt\n")
    (root / "token").write_text("fixture-launcher-token\n")
    return {
        "DOCKER_SOCKET": str(root / "fake.sock"),
        "SANDBOX_PROJECT": "fixture",
        "SANDBOX_IMAGE": "fixture:cpu",
        "SANDBOX_LAUNCHER_TASKS": str(root / "tasks"),
        "SANDBOX_LAUNCHER_WORKERS": str(root / "workers"),
        "SANDBOX_LAUNCHER_HOME": str(root / "home"),
        "SANDBOX_LAUNCHER_TOKEN_FILE": str(root / "token"),
        "SANDBOX_MAX_WORKERS": "2",
        "SANDBOX_WORKER_CPUS": "4",
        "SANDBOX_WORKER_MEMORY": "6g",
        "SANDBOX_WORKER_GPU": "nvidia.com/gpu=all",
        "SANDBOX_WORKER_RUNTIME": "runsc",
        "TZ": "UTC",
        "CLAUDE_CODE_OAUTH_TOKEN": "",
        "SANDBOX_AUTONOMOUS": "1",
    }


def contract_snapshot(root, launcher, handler):
    import email.message
    import io
    import re

    task = "t-20261201-002731-fd9b"
    sid = "aa136373-d463-4ebf-b05a-0d1426fce718"

    def http(method, path, doc=None, key=True):
        h = object.__new__(handler)
        h.path = path
        h.command = method
        h.request_version = "HTTP/1.1"
        h.requestline = f"{method} {path} HTTP/1.1"
        h.client_address = ("192.0.2.1", 12345)
        h.close_connection = False
        h.headers = email.message.Message()
        if key:
            h.headers["Authorization"] = "Bearer fixture-launcher-token"
        payload = json.dumps(doc).encode() if doc is not None else b""
        h.headers["Content-Length"] = str(len(payload))
        h.rfile = io.BytesIO(payload)
        h.wfile = io.BytesIO()
        getattr(h, "do_" + method)()
        # BaseHTTPRequestHandler includes the interpreter's version in Server.
        return re.sub(r"Python/[^\r\n ]+", "Python/<version>", h.wfile.getvalue().decode())

    answers = {
        "health": http("GET", "/healthz", key=False),
        "turn": http("POST", "/turn", {"task": task, "turn": 1}),
        "task": http("GET", "/task/" + task),
        "session": http("POST", "/session", {"session": sid}),
        "session_reuse": http("POST", "/session", {"session": sid}),
        "workers": http("GET", "/workers"),
        "bad_task": http("GET", "/task/invalid"),
        "bad_turn": http("POST", "/turn", {"task": task, "turn": 0}),
        "not_found": http("GET", "/missing"),
        "unauthorized": http("GET", "/workers", key=False),
    }
    stop(launcher, task, "fixture")
    stop(launcher, "s-" + sid, "fixture")
    sweep_networks(launcher)
    state = {p.name: p.read_text() for p in sorted((root / "workers/.launcher").iterdir())}
    return {"requests": FakeDocker.state["requests"], "http": answers, "state": state}


class LauncherContractTest(unittest.TestCase):
    def test_complete_requests_and_http_match_original(self):
        from pathlib import Path
        from sandboxd.launcher.http import make_handler

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = contract_environment(root)
            FakeDocker.state = {"containers": {}, "created": [], "execs": [], "networks": []}
            with (
                patch.dict(os.environ, env, clear=True),
                patch("sandboxd.launcher.docker.UnixConnection", FakeConnection),
                patch("time.time", return_value=1796040000.0),
                patch("secrets.token_urlsafe", return_value="fixture-session-key-000000000000"),
                patch("os.chown"),
            ):
                launcher = Launcher(replace(Config.from_env(), start_timeout=5))
                result = contract_snapshot(root, launcher, make_handler(launcher))
            expected = json.loads((Path(ROOT) / "tests/golden/sandbox_launcher.json").read_text())
            # The Date header uses GMT; all variable timestamps and the session key are fixed.
            self.assertEqual(result, expected)


class DockerTransportTest(unittest.TestCase):
    def test_unix_connection_uses_configured_socket_and_timeout(self):
        import socket
        from sandboxd.launcher.docker import UnixConnection

        with patch("sandboxd.launcher.docker.socket.socket") as create:
            connection = UnixConnection("/fixture/docker.sock", timeout=8)
            connection.connect()
            create.assert_called_once_with(socket.AF_UNIX, socket.SOCK_STREAM)
            create.return_value.settimeout.assert_called_once_with(8)
            create.return_value.connect.assert_called_once_with("/fixture/docker.sock")
