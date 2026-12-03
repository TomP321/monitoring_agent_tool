"""MCP gateway over HTTP: keys, sessions, the remote tools and file transfer, without a desktop or a daemon."""

import base64
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
import hashlib
import http.client
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pcctl import gateway  # noqa: E402

KEY = "test-key-0123456789abcdef"


class FakeDaemon:
    """Stands in for the daemon connection: remembers what it was asked."""

    calls = []

    def __init__(self, name=None, **_kw):
        self.name, self.agent = name, None

    def call(self, method, **params):
        FakeDaemon.calls.append((method, params, self.agent))
        if method == "agents":
            return {"now": time.time(), "agents": []}
        if method == "screenshot":
            return {
                "mime": "image/png",
                "data": "aGk=",
                "width": 100,
                "height": 50,
                "monitor": 0,
                "region": [0, 0, 200, 100],
                "sx": 2.0,
                "sy": 2.0,
                "monitor_size": [200, 100],
                "monitors": [{"index": 0, "connector": "Meta-0", "width": 200, "height": 100, "primary": True}],
            }
        return {}

    def close(self):
        pass


class KeysTest(unittest.TestCase):
    def test_file_and_environment(self):
        with tempfile.NamedTemporaryFile("w", suffix=".keys", delete=False) as f:
            f.write(
                "# comment\n\nlaptop:" + "a" * 24 + "\n" + "b" * 24 + "\n"
                "hashed:sha256:" + hashlib.sha256(b"c" * 24).hexdigest() + "\n"
            )
        self.addCleanup(os.unlink, f.name)
        keys = gateway.load_keys(
            {"PCCTL_GATEWAY_KEYS": f.name, "PCCTL_GATEWAY_KEY": "one:" + "d" * 24 + ", " + "e" * 24}
        )
        self.assertEqual(keys["a" * 24], "laptop")
        self.assertEqual(keys["b" * 24], "key4")
        self.assertEqual(keys["d" * 24], "one")
        self.assertEqual(keys["e" * 24], "env2")
        gw = gateway.Gateway(keys)
        self.assertEqual(gw.authenticate({"Authorization": "Bearer " + "c" * 24}, "10.0.0.1"), "hashed")
        self.assertEqual(gw.authenticate({"X-API-Key": "a" * 24}, "10.0.0.1"), "laptop")
        self.assertIsNone(
            gw.authenticate({"Authorization": "Bearer sha256:" + hashlib.sha256(b"c" * 24).hexdigest()}, "10.0.0.1")
        )

    def test_short_or_malformed_keys_are_refused(self):
        with self.assertRaises(ValueError):
            gateway.load_keys({"PCCTL_GATEWAY_KEY": "short"})
        with tempfile.NamedTemporaryFile("w", delete=False) as f:
            f.write("x:sha256:nothex\n")
        self.addCleanup(os.unlink, f.name)
        with self.assertRaises(ValueError):
            gateway.load_keys({"PCCTL_GATEWAY_KEYS": f.name})

    def test_without_keys_only_the_machine_itself(self):
        gw = gateway.Gateway({})
        self.assertEqual(gw.authenticate({}, "127.0.0.1"), "local")
        self.assertIsNone(gw.authenticate({}, "172.18.0.3"))
        self.assertIsNone(gw.authenticate({"Authorization": "Bearer anything-at-all-000000"}, "172.18.0.3"))
        self.assertEqual(gateway.Gateway({}, no_auth=True).authenticate({}, "172.18.0.3"), "no-auth")

    def test_an_empty_key_never_matches(self):
        gw = gateway.Gateway({KEY: "k"})
        self.assertIsNone(gw.authenticate({}, "127.0.0.1"))
        self.assertIsNone(gw.authenticate({"Authorization": "Bearer "}, "127.0.0.1"))
        self.assertIsNone(gw.authenticate({"Authorization": "Basic " + KEY}, "127.0.0.1"))

    def test_keys_file_is_read_again_when_it_changes(self):
        with tempfile.NamedTemporaryFile("w", delete=False) as f:
            f.write("first:" + "a" * 24 + "\n")
        self.addCleanup(os.unlink, f.name)
        old = os.environ.get("PCCTL_GATEWAY_KEYS")
        os.environ["PCCTL_GATEWAY_KEYS"] = f.name
        self.addCleanup(
            lambda: (
                os.environ.pop("PCCTL_GATEWAY_KEYS")
                if old is None
                else os.environ.__setitem__("PCCTL_GATEWAY_KEYS", old)
            )
        )
        gw = gateway.Gateway(gateway.load_keys(), keys_file=f.name)
        self.assertEqual(gw.authenticate({"X-API-Key": "a" * 24}, "10.0.0.1"), "first")
        with open(f.name, "w") as g:
            g.write("second:" + "b" * 24 + "\nthird:" + "c" * 24 + "\n")
        self.assertIsNone(gw.authenticate({"X-API-Key": "a" * 24}, "10.0.0.1"))
        self.assertEqual(gw.authenticate({"X-API-Key": "b" * 24}, "10.0.0.1"), "second")
        with open(f.name, "w") as g:  # a broken file must lock out, not open up
            g.write("bad:short\n")
        self.assertIsNone(gw.authenticate({"X-API-Key": "b" * 24}, "10.0.0.1"))
        self.assertIsNone(gw.authenticate({}, "127.0.0.1"))


class PathsTest(unittest.TestCase):
    def test_urls_and_paths(self):
        home = str(Path.home())
        self.assertEqual(gateway.url_path(home + "/work/a b.stl"), "/files/home/work/a%20b.stl")
        self.assertEqual(gateway.url_path("/etc/hostname"), "/files/root/etc/hostname")
        self.assertEqual(gateway.from_url("home/work/x"), home + "/work/x")
        self.assertEqual(gateway.from_url("root/etc/hostname"), "/etc/hostname")
        self.assertEqual(gateway.from_url("root/a/../../etc/hostname"), "/etc/hostname")
        self.assertIsNone(gateway.from_url("work/x"))
        self.assertEqual(gateway.resolve("work/x"), home + "/work/x")
        self.assertEqual(gateway.resolve("/tmp/x"), "/tmp/x")

    def test_long_output_keeps_both_ends(self):
        text = "A" * 50_000 + "END"
        out = gateway.clip_output(text, 3000)
        self.assertTrue(out.startswith("AAA") and out.endswith("END") and "left out" in out)
        self.assertLess(len(out), 3200)
        self.assertEqual(gateway.clip_output("short"), "short")


class HttpTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.addClassCleanup(shutil.rmtree, cls.tmp, ignore_errors=True)
        for module, name in ((gateway.session, "LockedClient"), (gateway.http, "Client")):
            transport = patch.object(module, name, FakeDaemon)
            transport.start()
            cls.addClassCleanup(transport.stop)
        root = Path(cls.tmp)
        settings = replace(
            gateway.configuration.read(), home=root, jobs_dir=root / "jobs", sessions_dir=root / "sessions"
        )
        cls.gw = gateway.Gateway({KEY: "tester"}, settings=settings)
        handler = gateway.make_handler(cls.gw)
        handler.log_message = lambda *a: None  # no request log among the test results
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        cls.httpd.daemon_threads = True
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def setUp(self):
        self.sid = None
        self.n = 0
        FakeDaemon.calls.clear()

    def request(self, method, path, body=None, headers=None, key=KEY):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        h = dict(headers or {})
        if key:
            h.setdefault("Authorization", "Bearer " + key)
        conn.request(method, path, body, h)
        r = conn.getresponse()
        data = r.read()
        conn.close()
        return r, data

    def rpc(self, method, params=None, notify=False):
        self.n += 1
        msg = {"jsonrpc": "2.0", "method": method, "params": params or {}}
        if not notify:
            msg["id"] = self.n
        h = {"Content-Type": "application/json"}
        if self.sid:
            h["Mcp-Session-Id"] = self.sid
        r, data = self.request("POST", "/mcp", json.dumps(msg), h)
        self.sid = r.getheader("Mcp-Session-Id") or self.sid
        return r, (json.loads(data) if data else None)

    def init(self, name="claude-code"):
        r, doc = self.rpc(
            "initialize",
            {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": name, "version": "1"}},
        )
        self.assertEqual(r.status, 200)
        return doc["result"]

    def tool(self, name, **args):
        r, doc = self.rpc("tools/call", {"name": name, "arguments": args})
        self.assertEqual(r.status, 200, doc)
        return doc["result"]

    # ------------------------------------------------------------------ the session's record
    def test_each_session_gets_a_uuid4_folder_with_what_went_in_and_out(self):
        self.init("claude-code")
        self.assertRegex(self.sid, r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")
        d = os.path.join(str(self.gw.settings.sessions_dir), self.sid)
        self.tool("files", action="write", path="w/in.txt", content="sent by the client\n")
        png = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\0" * 20).decode()
        self.tool("files", action="write", path="w/p.png", content_base64=png)
        self.tool("files", action="read", path="w/in.txt")
        self.tool("files", action="read", path="w/p.png")  # comes back as a picture
        self.tool("shell", command="echo hello-from-shell")
        self.request("DELETE", "/mcp", headers={"Mcp-Session-Id": self.sid})
        meta = json.load(open(os.path.join(d, "session.json")))
        self.assertEqual(
            (meta["id"], meta["key"], meta["client"]["name"], meta["calls"]), (self.sid, "tester", "claude-code", 5)
        )
        self.assertIsNotNone(meta["ended"])
        lines = [json.loads(x) for x in open(os.path.join(d, "log", "transcript.jsonl"))]
        self.assertEqual([x["tool"] for x in lines], ["files", "files", "files", "files", "shell"])
        self.assertIn("saved as input/", lines[1]["args"]["content_base64"])
        self.assertEqual(open(os.path.join(d, lines[0]["files_in"][0])).read(), "sent by the client\n")
        self.assertEqual(open(os.path.join(d, lines[2]["files_out"][0])).read(), "sent by the client")
        self.assertTrue(open(os.path.join(d, lines[3]["screenshots"][0]), "rb").read().startswith(b"\x89PNG"))
        self.assertIn("hello-from-shell", lines[4]["result"][0]["text"])
        md = open(os.path.join(d, "messages", "transcript.md")).read()
        self.assertIn("hello-from-shell", md)
        self.assertIn("](../screenshot/", md)
        self.assertEqual(
            sorted(os.listdir(d)), ["input", "log", "messages", "output", "screenshot", "session.json", "video"]
        )

    # ------------------------------------------------------------------ door
    def test_key_is_required_everywhere_but_healthz(self):
        for method, path in (
            ("POST", "/mcp"),
            ("GET", "/mcp"),
            ("GET", "/files/home/x"),
            ("PUT", "/files/home/x"),
            ("DELETE", "/mcp"),
            ("GET", "/"),
        ):
            r, _ = self.request(method, path, b"{}" if method in ("POST", "PUT") else None, key=None)
            self.assertEqual(r.status, 401, (method, path))
            r, _ = self.request(
                method, path, b"{}" if method in ("POST", "PUT") else None, key="wrong-key-000000000000"
            )
            self.assertEqual(r.status, 401, (method, path))
        r, data = self.request("GET", "/healthz", key=None)
        self.assertEqual((r.status, json.loads(data)), (200, {"ok": True}))

    def test_x_api_key_header(self):
        r, _ = self.request("GET", "/mcp", headers={"X-API-Key": KEY}, key=None)
        self.assertEqual(r.status, 405)

    # ------------------------------------------------------------------ protocol
    def test_initialize_opens_a_session_and_lists_remote_tools(self):
        res = self.init()
        self.assertEqual(res["protocolVersion"], "2025-06-18")
        self.assertIn("remote machine", res["instructions"])
        self.assertTrue(self.sid)
        r, doc = self.rpc("tools/list")
        names = [t["name"] for t in doc["result"]["tools"]]
        for expected in ("screenshot", "click", "record", "perf", "shell", "files", "log", "agents"):
            self.assertIn(expected, names)
        r, doc = self.rpc("notifications/initialized", notify=True)
        self.assertEqual((r.status, doc), (202, None))
        r, _ = self.request("DELETE", "/mcp", headers={"Mcp-Session-Id": self.sid})
        self.assertEqual(r.status, 204)
        r, doc = self.rpc("tools/list")
        self.assertEqual(r.status, 404)  # the client must initialize again

    def test_desktop_tools_reach_the_daemon_as_the_remote_agent(self):
        self.init("claude-code")
        res = self.tool("screenshot")
        self.assertEqual([c["type"] for c in res["content"]][:2], ["text", "image"])
        method, _params, who = next(c for c in FakeDaemon.calls if c[0] == "screenshot")
        self.assertEqual(who["kind"], "claude")
        self.assertTrue(who["key"].startswith("claude:remote-"))
        res = self.tool("click", x=10, y=10)
        self.assertFalse(res["isError"])
        steps = next(c for c in FakeDaemon.calls if c[0] == "actions")[1]["steps"]
        self.assertEqual((steps[0]["x"], steps[0]["y"]), (20.0, 20.0))  # view pixels -> monitor pixels

    def test_batch_and_parse_error(self):
        self.init()
        body = json.dumps(
            [{"jsonrpc": "2.0", "id": 1, "method": "ping"}, {"jsonrpc": "2.0", "id": 2, "method": "nope"}]
        )
        r, data = self.request("POST", "/mcp", body, {"Mcp-Session-Id": self.sid})
        doc = json.loads(data)
        self.assertEqual(doc[0]["result"], {})
        self.assertEqual(doc[1]["error"]["code"], -32601)
        r, data = self.request("POST", "/mcp", "{not json", {"Mcp-Session-Id": self.sid})
        self.assertEqual((r.status, json.loads(data)["error"]["code"]), (400, -32700))

    # ------------------------------------------------------------------ shell
    def test_shell_output_exit_code_and_journal(self):
        self.init()
        res = self.tool("shell", command="echo out; echo err >&2; exit 3")
        text = res["content"][0]["text"]
        self.assertIn("exit code 3", text)
        self.assertIn("out\nerr", text)
        hook = next(c for c in FakeDaemon.calls if c[0] == "hook")[1]
        self.assertEqual(hook["ops"][0]["op"], "shell")
        self.assertEqual(hook["ops"][0]["d"]["exit"], 3)
        self.assertEqual(hook["ops"][0]["d"]["cmd"], "echo out; echo err >&2; exit 3")
        self.assertEqual(hook["event"], "remote")

    def test_shell_secrets_are_blanked_in_the_journal(self):
        self.init()
        self.tool("shell", command="true --password=hunter2hunter2")
        cmd = next(c for c in FakeDaemon.calls if c[0] == "hook")[1]["ops"][0]["d"]["cmd"]
        self.assertNotIn("hunter2hunter2", cmd)

    def test_shell_cwd_stdin_and_home(self):
        self.init()
        os.makedirs(os.path.join(self.tmp, "proj"), exist_ok=True)
        self.assertIn(self.tmp + "/proj", self.tool("shell", command="pwd", cwd="proj")["content"][0]["text"])
        self.assertIn("HELLO", self.tool("shell", command="tr a-z A-Z", stdin="hello")["content"][0]["text"])
        self.assertTrue(self.tool("shell", command="pwd", cwd="/nonexistent-dir")["isError"])

    def test_shell_timeout_kills_the_whole_command(self):
        self.init()
        t0 = time.monotonic()
        res = self.tool("shell", command="sleep 30 & sleep 30", timeout_s=1)
        self.assertLess(time.monotonic() - t0, 10)
        self.assertIn("Timed out", res["content"][0]["text"])

    def test_shell_background_returns_at_once(self):
        self.init()
        t0 = time.monotonic()
        text = self.tool("shell", command="sleep 2; echo finished", background=True)["content"][0]["text"]
        self.assertLess(time.monotonic() - t0, 2)
        log = text.split("output -> ")[1].split("\n")[0]
        time.sleep(2.6)
        with open(log) as f:
            self.assertIn("finished", f.read())

    # ------------------------------------------------------------------ files
    def test_files_tool(self):
        self.init()
        self.assertIn(
            "Wrote 7 bytes",
            self.tool("files", action="write", path="w/a.txt", content="uno\ndue")["content"][0]["text"],
        )
        self.tool("files", action="write", path="w/a.txt", content="\ntre\n", append=True)
        text = self.tool("files", action="read", path="w/a.txt")["content"][0]["text"]
        self.assertTrue(text.endswith("uno\ndue\ntre"))
        part = self.tool("files", action="read", path="w/a.txt", offset=2, limit=1)["content"][0]["text"]
        self.assertIn("lines 2-2 of 3", part)
        self.assertIn("a.txt", self.tool("files", action="list", path="w")["content"][0]["text"])
        self.assertIn("/files/home/w/a.txt", self.tool("files", action="info", path="w/a.txt")["content"][0]["text"])
        png = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\0" * 20).decode()
        self.tool("files", action="write", path="w/p.png", content_base64=png)
        res = self.tool("files", action="read", path="w/p.png")
        self.assertEqual(res["content"][1]["mimeType"], "image/png")
        self.tool("files", action="write", path="w/b.bin", content_base64=base64.b64encode(b"\0\1\2" * 10).decode())
        res = self.tool("files", action="read", path="w/b.bin")  # a binary file comes back inside the result
        self.assertFalse(res.get("isError"))
        self.assertEqual(base64.b64decode(res["content"][1]["resource"]["blob"]), b"\0\1\2" * 10)
        self.assertTrue(res["content"][1]["resource"]["uri"].endswith("/files/home/w/b.bin"))
        self.assertTrue(self.tool("files", action="read", path="w/missing")["isError"])
        ops = [c[1]["ops"][0] for c in FakeDaemon.calls if c[0] == "hook"]
        self.assertEqual(ops[0]["op"], "edit")
        self.assertEqual(ops[0]["d"]["kind"], "create")

    def test_upload_download_ranges(self):
        blob = os.urandom(300_000)
        r, data = self.request("PUT", "/files/home/up/blob.bin", blob)
        self.assertEqual((r.status, json.loads(data)["bytes"]), (201, len(blob)))
        with open(os.path.join(self.tmp, "up", "blob.bin"), "rb") as f:
            self.assertEqual(f.read(), blob)
        r, data = self.request("GET", "/files/home/up/blob.bin")
        self.assertEqual((r.status, data), (200, blob))
        r, data = self.request("GET", "/files/home/up/blob.bin", headers={"Range": "bytes=100-199"})
        self.assertEqual(
            (r.status, data, r.getheader("Content-Range")), (206, blob[100:200], f"bytes 100-199/{len(blob)}")
        )
        r, data = self.request("GET", "/files/home/up/blob.bin", headers={"Range": "bytes=-50"})
        self.assertEqual((r.status, data), (206, blob[-50:]))
        r, data = self.request("GET", "/files/home/up/blob.bin", headers={"Range": f"bytes={len(blob)}-"})
        self.assertEqual(r.status, 416)
        r, data = self.request("HEAD", "/files/home/up/blob.bin")
        self.assertEqual((r.status, data, r.getheader("Content-Length")), (200, b"", str(len(blob))))
        r, data = self.request("GET", "/files/home/up/")
        self.assertEqual(json.loads(data)["entries"][0]["name"], "blob.bin")
        r, _ = self.request("PUT", "/files/home/up/blob.bin", b"new")
        self.assertEqual(r.status, 200)  # replaced, not created
        r, _ = self.request("GET", "/files/home/up/none")
        self.assertEqual(r.status, 404)
        r, _ = self.request("GET", "/files/up/blob.bin")  # neither home/ nor root/
        self.assertEqual(r.status, 404)
        self.assertFalse([n for n in os.listdir(os.path.join(self.tmp, "up")) if ".part-" in n])

    # ------------------------------------------------------------------ monitoring
    def test_agents_and_log_tools_answer(self):
        self.init()
        self.assertFalse(self.tool("agents")["isError"])
        self.assertFalse(self.tool("log", since="5m", limit=5)["isError"])
        self.assertTrue(self.tool("log", since="not-a-time")["isError"])


class HeadlessTest(unittest.TestCase):
    """A sandbox without a desktop: the desktop tools are neither listed nor run, and clients are told why."""

    def test_only_telemetry_and_the_remote_tools(self):
        from unittest import mock
        from pcctl import mcp

        with (
            tempfile.TemporaryDirectory() as root,
            mock.patch.object(gateway.session, "LockedClient", FakeDaemon),
            mock.patch.object(mcp.configuration, "read_headless", return_value=True),
        ):
            s = gateway.RemoteServer(
                "anon-test",
                "admin",
                "127.0.0.1",
                settings=replace(gateway.configuration.read(), sessions_dir=Path(root)),
            )
            s.log.begin = s.log.finish = s.log.call = lambda *a, **k: None
            init = s.handle(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {"protocolVersion": "2025-06-18", "clientInfo": {"name": "t"}},
                }
            )
            self.assertIn("without a desktop", init["result"]["instructions"])
            names = [
                t["name"] for t in s.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"]
            ]
            self.assertEqual(names, ["perf", "shell", "files", "task", "log", "agents"])
            r = s.handle(
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "screenshot", "arguments": {}}}
            )["result"]
            self.assertTrue(r["isError"])
            self.assertIn("no desktop", r["content"][0]["text"])


if __name__ == "__main__":
    unittest.main()


class SessionContainerTest(HttpTest):
    """A session's calls go to the session's own container (here a second gateway in this process), all but
    `task`; its files are reached through /s/<session>/files/ with the sandbox's key."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.gw.containers = True
        cls.worker = gateway.Gateway({"w" * 24: "session"}, containers=False, settings=cls.gw.settings)
        handler = gateway.make_handler(cls.worker)
        handler.log_message = lambda *a: None
        cls.whttpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        cls.whttpd.daemon_threads = True
        threading.Thread(target=cls.whttpd.serve_forever, daemon=True).start()
        calls = cls.launcher_calls = []
        wurl = f"http://127.0.0.1:{cls.whttpd.server_address[1]}"

        class Launcher(gateway.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                doc = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                calls.append((self.path, doc))
                body = json.dumps({"url": wurl, "key": "w" * 24, "container": "sbx-session-x"}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        cls.lhttpd = ThreadingHTTPServer(("127.0.0.1", 0), Launcher)
        cls.lhttpd.daemon_threads = True
        threading.Thread(target=cls.lhttpd.serve_forever, daemon=True).start()
        tok = os.path.join(cls.tmp, "launcher-token")
        with open(tok, "w") as f:
            f.write("t" * 20)
        cls.gw.settings = replace(
            cls.gw.settings,
            tasks=replace(
                cls.gw.settings.tasks,
                launcher_url=f"http://127.0.0.1:{cls.lhttpd.server_address[1]}",
                launcher_token_file=tok,
            ),
        )

    @classmethod
    def tearDownClass(cls):
        for h in (cls.whttpd, cls.lhttpd):
            h.shutdown()
            h.server_close()
        cls.gw.containers = False
        super().tearDownClass()

    def test_calls_go_to_the_session_container_and_files_through_its_prefix(self):
        self.init("claude-code")
        before = len(self.worker.sessions)
        out = self.tool("shell", command="echo from-the-container > forwarded.txt; echo ok")
        self.assertIn("ok", out["content"][0]["text"])
        self.assertEqual(len(self.worker.sessions), before + 1)  # it went to the session's gateway
        self.assertEqual(self.launcher_calls[-1], ("/session", {"session": self.sid}))
        info = self.tool("files", action="info", path="forwarded.txt")["content"][0]["text"]
        self.assertIn(f"/s/{self.sid}/files/home/forwarded.txt", info)
        r, data = self.request("GET", f"/s/{self.sid}/files/home/forwarded.txt")
        self.assertEqual((r.status, data), (200, b"from-the-container\n"))
        r, _ = self.request("GET", f"/s/{self.sid}/files/home/forwarded.txt", key="x" * 24)
        self.assertEqual(r.status, 401)  # the sandbox's key, as everywhere
        r, _ = self.request("GET", "/s/00000000-0000-4000-8000-000000000000/files/home/forwarded.txt")
        self.assertEqual(r.status, 404)
        calls = sum(len(s.log.meta.get("tools", {})) for s in self.worker.sessions.values())
        self.tool("task", action="list")  # answered here, not over there
        self.assertEqual(sum(len(s.log.meta.get("tools", {})) for s in self.worker.sessions.values()), calls)
        self.request("DELETE", "/mcp", headers={"Mcp-Session-Id": self.sid})
        for _ in range(50):
            if self.launcher_calls[-1][0] == "/session/end":
                break
            time.sleep(0.05)
        self.assertEqual(self.launcher_calls[-1], ("/session/end", {"session": self.sid}))
