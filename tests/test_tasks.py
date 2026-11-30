"""Tasks for the machine's own agents: a message and files in, a message and files out (pcctl/tasks.py)."""

import base64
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
printf '{"type":"result","result":"done: %s","session_id":"%s","total_cost_usd":0.01}\n' \
  "$(echo "$prompt" | tail -n 1)" "$(echo "$@" | sed -n 's/.*\(--session-id\|--resume\) \([^ ]*\).*/\2/p')"
"""


class TaskTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        old = tasks.ROOT
        tasks.ROOT = os.path.join(self.tmp, "tasks")
        self.addCleanup(setattr, tasks, "ROOT", old)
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
        d, meta, _p = tasks.create("claude", "make png", [
            {"name": "data/a.csv", "content": "x,y\n1,2\n"},
            {"name": "b.bin", "content_base64": base64.b64encode(b"\0\1\2").decode()}], None, self.env)
        self.assertEqual(open(os.path.join(d, "in", "data", "a.csv")).read(), "x,y\n1,2\n")
        self.wait(d, meta)
        done, code, msg, info = tasks.turn_result(d, meta, 1)
        self.assertEqual((done, code, msg, info["total_cost_usd"]), (True, 0, "done: make png", 0.01))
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
