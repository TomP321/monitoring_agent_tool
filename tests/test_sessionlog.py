"""The record of one MCP session (pcctl/sessionlog.py): the request as markdown in input/, beside its files."""

import json
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from pcctl import sessionlog  # noqa: E402


class SessionLogTest(unittest.TestCase):
    def test_task_request_markdown_attachments_and_answer(self):
        root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        log = sessionlog.SessionLog(None, "admin", "1.2.3.4", root=root)
        log.call(
            "task",
            {
                "action": "start",
                "message": "Risolvi x^3 - 3x + 1 = 0",
                "model": "opus",
                "files": [{"name": "dati/valori.csv", "content": "x\n1\n"}],
            },
            {
                "content": [
                    {
                        "type": "text",
                        "text": "Task t-20261130-170000-abcd · claude · message 1 · answer\n\nLe radici sono ...",
                    },
                    {
                        "type": "resource",
                        "resource": {
                            "uri": "https://h/files/home/work/tasks/t/out/grafico.png",
                            "mimeType": "image/png",
                            "blob": "iVBORw0KGgo=",
                        },
                    },
                    {
                        "type": "resource",
                        "resource": {
                            "uri": "https://h/files/home/work/tasks/t/out/esempi/../facile.txt",
                            "mimeType": "text/plain",
                            "text": "1 2 3",
                        },
                    },
                ]
            },
            1500,
        )
        d = log.dir
        self.assertEqual(sorted(os.listdir(os.path.join(d, "input"))), ["0001-task", "0001-task.md"])
        md = open(os.path.join(d, "input", "0001-task.md")).read()
        self.assertIn("Risolvi x^3 - 3x + 1 = 0", md)
        self.assertIn("t-20261130-170000-abcd", md)
        self.assertIn("(0001-task/dati_valori.csv)", md)
        self.assertEqual(open(os.path.join(d, "input", "0001-task", "dati_valori.csv")).read(), "x\n1\n")
        self.assertIn("Le radici sono", open(os.path.join(d, "messages", "0001-task-t-20261130-170000-abcd.md")).read())
        self.assertEqual(sorted(os.listdir(os.path.join(d, "output"))), ["0001-task", "0001-task.md"])
        out = open(os.path.join(d, "output", "0001-task.md")).read()
        self.assertIn("Le radici sono", out)
        self.assertIn("(0001-task/grafico.png)", out)
        self.assertTrue(os.path.isfile(os.path.join(d, "output", "0001-task", "grafico.png")))
        self.assertEqual(open(os.path.join(d, "output", "0001-task", "esempi", "facile.txt")).read(), "1 2 3")

    def test_busy_while_a_call_runs(self):
        root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        log = sessionlog.SessionLog(None, "admin", "1.2.3.4", root=root)
        meta = lambda: json.load(open(os.path.join(log.dir, "session.json")))
        log.begin("task")
        self.assertEqual(meta()["busy"], 1)
        self.assertIsNotNone(meta()["busy_since"])
        log.call("task", {"action": "list"}, {"content": [{"type": "text", "text": "no tasks"}]}, 10)
        self.assertEqual(meta()["busy"], 0)
        self.assertIsNone(meta()["busy_since"])
        self.assertEqual(meta()["calls"], 1)
        log.begin("shell")
        log.finish()  # a call that raised: not recorded, not busy either
        self.assertEqual((meta()["busy"], meta()["calls"]), (0, 1))


if __name__ == "__main__":
    unittest.main()
