"""Tasks for the machine's own agents: a message and files in, a message and files out (pcctl/tasks.py)."""

import base64
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
import json
import os
import shutil
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from pcctl import tasks  # noqa: E402

FAKE_CLAUDE = r"""#!/bin/sh
# a stand-in for `claude -p --output-format json`: remembers its arguments, answers from the prompt
prompt=$(cat)
echo "$@" >> args.log
mkdir -p out
case "$prompt" in *"make png"*) printf '\211PNG\r\n\032\nfake' > out/pic.png ;; esac
printf 'hello %s\n' "$(ls in | tr '\n' ' ')" > out/answer.txt
printf '{"type":"system","subtype":"init"}\n'
printf '{"type":"rate_limit_event","rate_limit_info":{"unifiedWindows":{"five_hour":{"utilization":0.27,"resetsAt":100},"seven_day":{"utilization":0.33,"resetsAt":200}}}}\n'
printf '{"type":"rate_limit_event","rate_limit_info":{"unifiedWindows":{"five_hour":{"utilization":0.31,"resetsAt":100},"seven_day":{"utilization":0.34,"resetsAt":200}}}}\n'
printf '{"type":"result","result":"done: %s","session_id":"%s","total_cost_usd":0.01}\n' \
  "$(echo "$prompt" | tail -n 1)" "$(echo "$@" | sed -n 's/.*\(--session-id\|--resume\) \([^ ]*\).*/\2/p')"
"""


class TaskTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.settings = replace(
            tasks.configuration.read(), root=Path(self.tmp) / "tasks", limits=Path(self.tmp) / "limits.jsonl"
        )
        settings_patch = patch.object(tasks.configuration, "read", side_effect=lambda: self.settings)
        settings_patch.start()
        self.addCleanup(settings_patch.stop)
        bindir = os.path.join(self.tmp, "bin")
        os.makedirs(bindir)
        with open(os.path.join(bindir, "claude"), "w") as f:
            f.write(FAKE_CLAUDE)
        os.chmod(os.path.join(bindir, "claude"), 0o755)
        self.env = dict(os.environ, PATH=bindir + os.pathsep + os.environ["PATH"])

    def wait(self, d, meta):
        for _ in range(100):
            if not tasks.state(d, meta)["running"]:
                return
            time.sleep(0.05)
        self.fail("the task did not end")

    def test_message_and_files_in_answer_and_files_out_then_reply(self):
        d, meta, _p = tasks.create(
            "claude",
            "make png",
            [
                {"name": "data/a.csv", "content": "x,y\n1,2\n"},
                {"name": "b.bin", "content_base64": base64.b64encode(b"\0\1\2").decode()},
            ],
            None,
            self.env,
        )
        self.assertEqual(open(os.path.join(d, "in", "data", "a.csv")).read(), "x,y\n1,2\n")
        self.wait(d, meta)
        done, code, msg, info = tasks.turn_result(d, meta, 1)
        self.assertEqual((done, code, msg, info["total_cost_usd"]), (True, 0, "done: make png", 0.01))
        tasks.turn_result(d, meta, 1)  # read twice: the limits are written down once
        lim = [json.loads(x) for x in open(self.settings.limits)]
        self.assertEqual(len(lim), 2)  # start and end of the turn
        self.assertEqual(
            (lim[0]["source"], lim[0]["five_hour"]["used_pct"], lim[0]["seven_day"]["used_pct"]),
            ("task-start", 27.0, 33.0),
        )
        self.assertEqual((lim[1]["source"], lim[1]["five_hour"]["used_pct"]), ("task-end", 31.0))
        self.assertLessEqual(lim[0]["t"], lim[1]["t"])
        files = tasks.out_files(d)
        self.assertEqual([f[0] for f in files], ["answer.txt", "pic.png"])
        blocks = tasks.file_blocks(files, lambda p: "https://h" + p)
        self.assertEqual([b["type"] for b in blocks], ["resource", "image", "resource"])
        self.assertEqual(blocks[0]["resource"]["text"], "hello b.bin data \n")
        self.assertTrue(base64.b64decode(blocks[2]["resource"]["blob"]).startswith(b"\x89PNG"))
        links = tasks.file_blocks(files, lambda p: "https://h" + p, inline=False)
        self.assertEqual({b["type"] for b in links}, {"resource_link"})
        # the next message continues the same session of the agent
        d2, meta2, _p = tasks.reply(meta["id"], "second", [], self.env)
        self.wait(d2, meta2)
        self.assertEqual(tasks.turn_result(d2, meta2, 2)[2], "done: second")
        args = open(os.path.join(d, "args.log")).read().splitlines()
        self.assertIn(f"--session-id {meta['session']}", args[0])
        self.assertIn(f"--resume {meta['session']}", args[1])
        self.assertIn(meta["id"], tasks.listing())

    def test_names_cannot_leave_the_task_and_ids_are_checked(self):
        d, meta, _p = tasks.create("claude", "x", [{"name": "../../etc/evil", "content": "no"}], None, self.env)
        self.assertTrue(os.path.isfile(os.path.join(d, "in", "etc", "evil")))
        self.wait(d, meta)
        with self.assertRaises(tasks.TaskError):
            tasks.task_dir("../../etc")
        with self.assertRaises(tasks.TaskError):
            tasks.create("gpt", "x", [], None, self.env)

    def test_large_files_come_back_as_links(self):
        d, meta, _p = tasks.create("claude", "x", [], None, self.env)
        self.wait(d, meta)
        with open(os.path.join(d, "out", "big.bin"), "wb") as f:
            f.write(b"\0" * (tasks.INLINE_FILE + 1))
        blocks = tasks.file_blocks(tasks.out_files(d), lambda p: "https://h" + p)
        kinds = {b.get("name") or b["resource"]["uri"].rsplit("/", 1)[-1]: b["type"] for b in blocks}
        self.assertEqual(kinds["big.bin"], "resource_link")
        self.assertEqual(kinds["answer.txt"], "resource")


if __name__ == "__main__":
    unittest.main()


class LauncherTaskTest(unittest.TestCase):
    """With a launcher the agent runs in a container of its own: here a fake launcher runs `pcctl task-run`
    itself, as the container would."""

    wait = TaskTest.wait

    def setUp(self):
        TaskTest.setUp(self)
        import http.server
        import threading

        calls = self.calls = []
        test = self

        class Fake(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def reply(self, doc, code=200):
                body = json.dumps(doc).encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                assert self.headers["Authorization"] == "Bearer " + "k" * 20
                doc = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                calls.append(doc)
                if test.refuse:
                    return self.reply({"error": "6 tasks are already running"}, 409)
                d = os.path.join(test.settings.root, doc["task"])
                test.proc = __import__("subprocess").Popen(
                    [
                        sys.executable,
                        "-c",
                        "import sys; sys.path.insert(0, %r); from pcctl import tasks, taskview; "
                        "taskview.open_window = lambda *a: None; sys.exit(tasks.run_turn(%r, %d))"
                        % (ROOT, d, doc["turn"]),
                    ],
                    env=test.env,
                )
                self.reply({"exec": "e%d" % doc["turn"], "container": "sandbox-task-x"})

            def do_GET(self):
                n = len(calls)
                self.reply(
                    {
                        "worker": "running",
                        "turn": {"n": n, "exec": "e%d" % n, "running": test.proc.poll() is None and not test.gone},
                    }
                )

        self.refuse = self.gone = False
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.shutdown)
        tok = os.path.join(self.tmp, "token")
        open(tok, "w").write("k" * 20)
        self.settings = replace(
            self.settings, launcher_url=f"http://127.0.0.1:{srv.server_port}", launcher_token_file=tok
        )

    def test_turns_run_in_the_task_container_and_a_vanished_one_is_lost(self):
        d, meta, proc = tasks.create("claude", "hello", [], None, self.env)
        self.assertIsNone(proc)
        self.assertEqual(self.calls, [{"task": meta["id"], "turn": 1}])
        self.assertEqual(meta["turns"][0]["exec"], "e1")
        self.wait(d, meta)
        done, code, msg, _info = tasks.turn_result(d, meta, 1)
        self.assertEqual((done, code), (True, 0))
        self.assertIn("done: hello", msg)
        self.gone = True  # the container went away during the next turn, without an answer
        d, meta, _p = tasks.reply(meta["id"], "again", [], self.env)
        self.proc.kill()
        self.proc.wait()
        st = tasks.state(d, meta)
        self.assertTrue(st.get("lost") or not st["running"])

    def test_a_refusal_of_the_launcher_is_the_task_error(self):
        self.refuse = True
        with self.assertRaises(tasks.TaskError) as e:
            tasks.create("claude", "hello", [], None, self.env)
        self.assertIn("already running", str(e.exception))
