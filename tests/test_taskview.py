"""The live view of a task's work (pcctl/taskview.py): Claude Code and Codex output made readable, and the window
opened only where the config asks for it."""

import contextlib
import io
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from pcctl import taskview  # noqa: E402

CLAUDE = [
    {"type": "system", "subtype": "init", "model": "claude-opus-5-5", "cwd": "/w/t-1"},
    {"type": "assistant", "message": {"content": [{"type": "text", "text": "Reading the input."}]}},
    {
        "type": "assistant",
        "message": {
            "content": [
                {"type": "tool_use", "name": "Bash", "input": {"command": "cat in/a.txt", "description": "Show a"}}
            ]
        },
    },
    {"type": "user", "message": {"content": [{"type": "tool_result", "content": "42\n"}]}},
    {
        "type": "assistant",
        "message": {
            "content": [{"type": "tool_use", "name": "Write", "input": {"file_path": "out/r.txt", "content": "84"}}]
        },
    },
    {
        "type": "assistant",
        "message": {
            "content": [{"type": "tool_use", "name": "mcp__pc__click", "input": {"x": 10, "y": 20, "screenshot": True}}]
        },
    },
    {
        "type": "result",
        "subtype": "success",
        "duration_ms": 5000,
        "num_turns": 3,
        "usage": {"input_tokens": 1000, "output_tokens": 500},
    },
]
CODEX = [
    {"type": "thread.started", "thread_id": "abc"},
    {"type": "item.completed", "item": {"type": "error", "message": "--dangerously-bypass-hook-trust is on"}},
    {"type": "item.completed", "item": {"type": "agent_message", "text": "Computing the mean."}},
    {"type": "item.started", "item": {"type": "command_execution", "command": "cat in/v.txt"}},
    {
        "type": "item.completed",
        "item": {
            "type": "command_execution",
            "command": "cat in/v.txt",
            "aggregated_output": "10\n20\n",
            "exit_code": 0,
        },
    },
    {"type": "item.completed", "item": {"type": "file_change", "changes": [{"kind": "add", "path": "out/m.txt"}]}},
    {"type": "turn.completed", "usage": {"input_tokens": 3000, "output_tokens": 100}},
]


def plain(text):
    return re.sub(r"\x1b\[[0-9;]*m", "", text)


class ViewTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.d, "out"))
        self.addCleanup(shutil.rmtree, self.d)

    def task(self, agent, events, exit_code="0"):
        with open(os.path.join(self.d, "task.json"), "w") as f:
            json.dump(
                {"id": "t-1", "agent": agent, "turns": [{"n": 1, "message": "Do it", "files_in": ["in/a.txt"]}]}, f
            )
        with open(os.path.join(self.d, "turn-1.out"), "w") as f:
            f.write("not json\n" + "".join(json.dumps(e) + "\n" for e in events))
        with open(os.path.join(self.d, "turn-1.exit"), "w") as f:
            f.write(exit_code + "\n")
        open(os.path.join(self.d, "out", "r.txt"), "w").close()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            taskview.follow(self.d, 1, linger=0, poll=0)
        return plain(buf.getvalue())

    def test_claude(self):
        out = self.task("claude", CLAUDE)
        for want in (
            "Task t-1 · message 1 · claude",
            "Do it",
            "in/a.txt",
            "claude-opus-5-5",
            "Reading the input.",
            "$ Show a",
            "cat in/a.txt",
            "│ 42",
            "✎ Write out/r.txt",
            "click",
            "finished",
            "Files for the requester",
            "r.txt",
        ):
            self.assertIn(want, out)
        self.assertNotIn("screenshot", out)

    def test_codex(self):
        out = self.task("codex", CODEX)
        for want in ("codex", "Computing the mean.", "$ cat in/v.txt", "│ 10", "✎ add out/m.txt", "finished"):
            self.assertIn(want, out)
        self.assertNotIn("bypass", out)

    def test_failed_exit(self):
        out = self.task("claude", CLAUDE[:2], exit_code="1")
        self.assertIn("exited with code 1", out)

    def test_window_only_when_configured(self):
        with (
            mock.patch.object(taskview.config, "load", return_value={"task_window": False}),
            mock.patch.object(taskview.subprocess, "Popen") as popen,
        ):
            self.assertIsNone(taskview.open_window(self.d, 1))
            popen.assert_not_called()
        with (
            mock.patch.object(taskview.config, "load", return_value={"task_window": "maximized"}),
            mock.patch.object(taskview.subprocess, "Popen") as popen,
        ):
            taskview.open_window(self.d, 2)
            argv = popen.call_args[0][0]
            self.assertEqual(argv[0], taskview.config.BIN)
            self.assertIn("--window", argv)
            self.assertIn("--maximize", argv)
            self.assertEqual(argv[argv.index("task-view") + 1 : argv.index("task-view") + 3], [self.d, "2"])

    def test_terminal_recording_when_configured(self):
        with (
            mock.patch.object(taskview.config, "load", return_value={"task_window": False, "task_cast": True}),
            mock.patch.object(taskview.subprocess, "Popen") as popen,
        ):
            self.assertIsNone(taskview.open_window(self.d, 3))
            argv = popen.call_args[0][0]
            self.assertIn("--cast", argv)
            self.assertTrue(
                argv[-1].endswith(os.path.join("Videos", "pcctl", "terminal", os.path.basename(self.d) + "-turn3.cast"))
            )
            self.assertNotIn("--window", argv)

    def test_cast_is_asciicast_v2_with_the_view(self):
        self.task("claude", CLAUDE)
        path = os.path.join(self.d, "rec", "t-1-turn1.cast")
        with mock.patch.dict(os.environ):
            self.assertEqual(taskview.cast(self.d, 1, path), 0)
        lines = open(path, encoding="utf-8").read().splitlines()
        head = json.loads(lines[0])
        self.assertEqual((head["version"], head["width"]), (2, taskview.CAST_COLS))
        events = [json.loads(x) for x in lines[1:]]
        self.assertTrue(all(e[1] == "o" and isinstance(e[0], float | int) for e in events))
        text = plain("".join(e[2] for e in events))
        for want in ("Task t-1 · message 1 · claude", "$ Show a", "finished", "r.txt"):
            self.assertIn(want, text)
        self.assertNotIn("\n", text.replace("\r\n", ""))  # a terminal wants CR LF


if __name__ == "__main__":
    unittest.main()
