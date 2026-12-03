"""One container per task: what the launcher asks Docker for, and how it keeps the logins in step."""

import importlib.machinery
import importlib.util
import json
import os
import shutil
import socketserver
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler
from urllib.parse import unquote, urlsplit

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class FakeDocker(BaseHTTPRequestHandler):
    """Just enough of the Docker Engine API: containers created, started, listed; exec always succeeds."""

    protocol_version = "HTTP/1.1"
    state = None

    def log_message(self, *a):
        pass

    def address_string(self):
        return "docker"

    def reply(self, code, doc=None):
        body = json.dumps(doc).encode() if doc is not None else b""
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n)) if n else None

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
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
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


class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True


class LauncherTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        sock = os.path.join(self.tmp, "docker.sock")
        FakeDocker.state = self.state = {"containers": {}, "created": [], "execs": [], "networks": []}
        srv = Server(sock, FakeDocker)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.shutdown)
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
        old = {k: os.environ.get(k) for k in env}
        os.environ.update(env)
        self.addCleanup(
            lambda: [os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v) for k, v in old.items()]
        )
        loader = importlib.machinery.SourceFileLoader(
            "sandbox_launcher", os.path.join(ROOT, "sandbox/image/bin/sandbox-launcher")
        )
        spec = importlib.util.spec_from_loader("sandbox_launcher", loader)
        self.m = importlib.util.module_from_spec(spec)
        loader.exec_module(self.m)
        self.m.say = lambda *_a: None
        self.m.UID = self.m.GID = os.getuid()  # the test does not run as root
        self.m.START_TIMEOUT = 5

    def task(self, tid):
        os.makedirs(os.path.join(self.tasks, tid))
        open(os.path.join(self.tasks, tid, "turn-1.prompt"), "w").write("hi")

    def test_a_task_gets_its_own_container_home_and_task_folder(self):
        tid = "t-20261201-002731-fd9b"
        self.task(tid)
        answer = self.m.run_turn(tid, 1)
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
        self.m.run_turn(tid, 1)
        self.assertNotIn("DeviceRequests", self.state["created"][0]["HostConfig"])

    def test_graphics_card_by_cdi_name_or_nvidia_runtime(self):
        self.m.GPU = "nvidia.com/gpu=all"
        tid = "t-20261201-002731-bbbb"
        self.task(tid)
        self.m.run_turn(tid, 1)
        body = self.state["created"][0]
        self.assertEqual(body["HostConfig"]["DeviceRequests"], [{"Driver": "cdi", "DeviceIDs": ["nvidia.com/gpu=all"]}])
        self.assertIn("NVIDIA_DRIVER_CAPABILITIES=all", body["Env"])
        self.assertEqual(self.m.gpu_request("nvidia"), [{"Driver": "nvidia", "Count": -1, "Capabilities": [["gpu"]]}])

    def test_a_sandboxed_runtime_when_asked(self):
        tid = "t-20261201-000009-eeee"
        self.task(tid)
        self.m.run_turn(tid, 1)
        self.assertNotIn("Runtime", self.state["created"][-1]["HostConfig"])
        self.m.RUNTIME = "runsc"
        other = "t-20261201-000010-ffff"
        self.task(other)
        self.m.run_turn(other, 1)
        self.assertEqual(self.state["created"][-1]["HostConfig"]["Runtime"], "runsc")

    def test_too_many_tasks_at_once_are_refused(self):
        for i, tid in enumerate(("t-20261201-000001-aaaa", "t-20261201-000002-bbbb", "t-20261201-000003-cccc")):
            self.task(tid)
            if i < 2:
                self.m.run_turn(tid, 1)
            else:
                with self.assertRaises(RuntimeError) as e:
                    self.m.run_turn(tid, 1)
                self.assertIn("SANDBOX_MAX_WORKERS=2", str(e.exception))

    def test_at_the_limit_a_task_that_has_answered_makes_room(self):
        a, b, c = "t-20261201-000001-aaaa", "t-20261201-000002-bbbb", "t-20261201-000003-cccc"
        for tid in (a, b):
            self.task(tid)
            self.m.run_turn(tid, 1)
            self.m.RUNNING[tid] = "running"
        open(os.path.join(self.tasks, a, "turn-1.exit"), "w").write("0")  # a's agent has answered
        self.task(c)
        self.m.run_turn(c, 1)
        self.assertIsNone(self.m.inspect(a))
        self.assertIsNotNone(self.m.inspect(b))  # still working: left alone
        self.assertIsNotNone(self.m.inspect(c))

    def test_bad_requests_are_refused(self):
        with self.assertRaises(ValueError):
            self.m.run_turn("../../etc", 1)
        with self.assertRaises(ValueError):
            self.m.run_turn("t-20261201-000001-aaaa", 1)  # no such task: no prompt

    def test_a_renewed_login_reaches_the_sandbox_and_the_other_containers(self):
        a, b = "t-20261201-000001-aaaa", "t-20261201-000002-bbbb"
        for tid in (a, b):
            self.task(tid)
            self.m.run_turn(tid, 1)
        renewed = {"claudeAiOauth": {"expiresAt": 999, "refreshToken": "new"}}
        json.dump(renewed, open(os.path.join(self.workers, a, ".claude", ".credentials.json"), "w"))
        self.m.sync_logins()
        for home in (self.home, os.path.join(self.workers, b)):
            self.assertEqual(json.load(open(os.path.join(home, ".claude", ".credentials.json"))), renewed)


if __name__ == "__main__":
    unittest.main()


class SessionLauncherTest(LauncherTest):
    def test_a_session_gets_a_container_with_its_own_gateway_and_network(self):
        sid = "aa136373-d463-4ebf-b05a-0d1426fce718"
        answer = self.m.start_session(sid)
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
        self.assertEqual(self.m.start_session(sid)["key"], answer["key"])  # the same container again
        self.assertEqual(len(self.state["created"]), 1)
        with self.assertRaises(ValueError):
            self.m.start_session("../x")

    def test_tasks_and_sessions_are_capped_separately(self):
        self.m.MAX_SESSIONS = 1
        self.m.start_session("aa136373-d463-4ebf-b05a-0d1426fce718")
        tid = "t-20261201-000001-aaaa"
        self.task(tid)
        self.m.run_turn(tid, 1)  # a task still has room
        with self.assertRaises(RuntimeError) as e:
            self.m.start_session("bb136373-d463-4ebf-b05a-0d1426fce718")
        self.assertIn("SANDBOX_MAX_SESSIONS=1", str(e.exception))


class SweepTest(LauncherTest):
    def test_a_session_network_without_its_container_is_removed(self):
        self.m.sweep_networks()
        self.assertIn(
            ("/networks/sbx_s-cc136373d463/disconnect", {"Container": "main-container", "Force": True}),
            self.state["networks"],
        )
