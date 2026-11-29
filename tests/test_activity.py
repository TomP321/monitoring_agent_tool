"""What the agents' hooks report (activity.py) and the live state built from it (agents.py)."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pcctl import activity, agents, journal  # noqa: E402

CLAUDE = {"kind": "claude", "key": "claude:100"}
CODEX = {"kind": "codex", "key": "codex:200"}


def bash(command, **more):
    return dict({"tool_name": "Bash", "tool_input": {"command": command}, "cwd": "/work"}, **more)


class Redaction(unittest.TestCase):
    def test_tokens_and_passwords_are_blanked(self):
        for secret, text in (
                ("ghp_abcdefghijklmnopqrstuvwxyz0123456789", "git push https://x:ghp_abcdefghijklmnopqrstuvwxyz0123456789@github.com/a/b"),
                ("sk-ant-REALLYSECRETVALUE0123456789", "export ANTHROPIC_API_KEY=sk-ant-REALLYSECRETVALUE0123456789"),
                ("hunter2hunter2", "mysql --password=hunter2hunter2 -e 'select 1'"),
                ("s3cr3tvalue", "curl -H 'Authorization: Bearer s3cr3tvalue' https://api.example"),
                ("pa55word", "curl https://user:pa55word@example.com/x")):
            self.assertNotIn(secret, activity.redact(text), text)

    def test_ordinary_commands_are_left_alone(self):
        for text in ("git commit -m 'fix the token parser'", "ls -la ~/project", "echo $API_KEY",
                     "python3 -m unittest tests.test_journal", "grep -rn password_field src/"):
            self.assertEqual(activity.redact(text), text)


class ToolCalls(unittest.TestCase):
    def one(self, event, data, **kw):
        ops = activity.from_hook(event, data, **kw)
        self.assertEqual(len(ops), 1, ops)
        return ops[0]

    def test_shell_command(self):
        op = self.one("post-tool", bash("npm test", duration_ms=1200,
                                        tool_response={"stdout": "ok", "stderr": "", "interrupted": False}))
        self.assertEqual((op["op"], op["d"]["cmd"], op["ms"]), ("shell", "npm test", 1200))
        self.assertEqual(journal.describe(op), "$ npm test")

    def test_failed_command_has_exit_code_and_error(self):
        op = self.one("tool-failed", bash("ls /nope", error="Exit code 2\nls: cannot access '/nope'", duration_ms=9))
        self.assertEqual(op["d"]["exit"], 2)
        self.assertIn("cannot access", op["err"])
        self.assertEqual(journal.describe(op), "$ ls /nope (exit 2)")

    def test_codex_command_and_background(self):
        op = self.one("post-tool", bash(["bash", "-lc", "make -j8"], tool_response="done\n"))
        self.assertEqual(op["d"]["cmd"], "make -j8")
        op = self.one("post-tool", {"tool_name": "Bash", "tool_input": {"command": "npm run dev",
                                                                        "run_in_background": True}})
        self.assertEqual(journal.describe(op), "$ npm run dev [background]")

    def test_multiline_command_shows_first_line(self):
        op = self.one("post-tool", bash("python3 - <<'EOF'\nprint(1)\nprint(2)\nEOF"))
        self.assertEqual(journal.describe(op), "$ python3 - <<'EOF' …(+3 lines)")

    def test_text_can_be_left_out(self):
        op = self.one("post-tool", bash("echo secret-thing"), text=False)
        self.assertEqual(op["d"], {"chars": 17})
        self.assertIn("text not recorded", journal.describe(op))
        self.assertEqual(self.one("prompt", {"prompt": "do it"}, text=False)["d"], {"chars": 5})

    def test_edit_counts_lines_from_the_patch(self):
        op = self.one("post-tool", {"tool_name": "Edit", "cwd": "/work", "tool_input": {
            "file_path": "/work/a.py", "old_string": "x", "new_string": "y\nz"},
            "tool_response": {"structuredPatch": [{"lines": [" keep", "-x", "+y", "+z"]}]}})
        self.assertEqual(op["d"], {"path": "/work/a.py", "kind": "edit", "add": 2, "del": 1})
        self.assertEqual(journal.describe(op), "edit /work/a.py (+2 −1)")

    def test_write_create_and_overwrite(self):
        data = {"tool_name": "Write", "tool_input": {"file_path": "/work/n.txt", "content": "a\nb\n"},
                "tool_response": {"type": "create"}}
        self.assertEqual(self.one("post-tool", data)["d"], {"path": "/work/n.txt", "kind": "create", "add": 2})
        data["tool_response"] = {"type": "update"}
        self.assertEqual(self.one("post-tool", data)["d"]["kind"], "write")

    def test_apply_patch_lists_every_file(self):
        patch = ("*** Begin Patch\n*** Add File: new.py\n+one\n+two\n*** Update File: src/a.py\n@@\n-old\n+new\n"
                 "*** Delete File: gone.txt\n*** Update File: b.py\n*** Move to: c.py\n@@\n+x\n*** End Patch\n")
        for data in ({"tool_name": "apply_patch", "tool_input": {"patch": patch}, "cwd": "/work"},
                     bash(f"apply_patch <<'EOF'\n{patch}EOF")):
            ops = activity.from_hook("post-tool", data)
            self.assertEqual([(o["d"]["path"], o["d"]["kind"], o["d"]["add"], o["d"]["del"]) for o in ops],
                             [("/work/new.py", "create", 2, 0), ("/work/src/a.py", "edit", 1, 1),
                              ("/work/gone.txt", "delete", 0, 0), ("/work/b.py", "edit", 1, 0)])
            self.assertEqual(ops[3]["d"]["to"], "/work/c.py")

    def test_reads_searches_web_subagents_and_other_tools(self):
        self.assertEqual(self.one("post-tool", {"tool_name": "Read", "tool_input": {"file_path": "/a/b"}})["op"], "read")
        op = self.one("post-tool", {"tool_name": "Grep", "tool_input": {"pattern": "TODO", "path": "src"}, "cwd": "/w"})
        self.assertEqual(journal.describe(op), 'search "TODO" in /w/src')
        op = self.one("post-tool", {"tool_name": "WebFetch", "tool_input": {"url": "https://example.com"}})
        self.assertEqual(journal.describe(op), "web fetch https://example.com")
        op = self.one("post-tool", {"tool_name": "Agent", "tool_input": {"subagent_type": "Explore",
                                                                         "description": "find the parser"}})
        self.assertEqual(journal.describe(op), 'subagent Explore: "find the parser"')
        op = self.one("post-tool", {"tool_name": "mcp__gmail__search", "tool_input": {"query": "invoices"}})
        self.assertEqual(journal.describe(op), "tool mcp__gmail__search invoices")

    def test_pcctl_tools_are_left_to_the_daemon(self):
        self.assertEqual(activity.from_hook("post-tool", {"tool_name": "mcp__pc__click", "tool_input": {"x": 1}}), [])

    def test_lifecycle_events(self):
        self.assertEqual(journal.describe(self.one("prompt", {"prompt": "fix   the\ntest"})), 'prompt "fix the test"')
        self.assertEqual(journal.describe(self.one("stop", {"last_assistant_message": "Done."})),
                         'turn finished: "Done."')
        self.assertEqual(journal.describe(self.one("session-start", {"source": "startup", "model": "m1"})),
                         "session started (startup, m1)")
        self.assertEqual(journal.describe(self.one("session-end", {"reason": "exit"})), "session ended (exit)")
        op = self.one("notify", {"message": "Claude needs your permission", "notification_type": "permission_prompt"})
        self.assertEqual(journal.describe(op), "waiting for the user: Claude needs your permission")

    def test_prompts_written_by_the_harness(self):
        note = ("<task-notification>\n<task-id>b1</task-id>\n<status>completed</status>\n"
                "<summary>Background command \"build\" completed (exit code 0)</summary>\n</task-notification>")
        op = self.one("prompt", {"prompt": note})
        self.assertEqual(op["d"]["auto"], "task-notification")
        self.assertEqual(journal.describe(op), 'automatic prompt "Background command \\"build\\" completed (exit code 0)"')
        op = self.one("prompt", {"prompt": "<system-reminder>remember   the rules</system-reminder>"})
        self.assertEqual(journal.describe(op), 'automatic prompt "remember the rules"')
        self.assertNotIn("auto", self.one("prompt", {"prompt": "why does <b> not work?"})["d"])

    def test_opencode_tools(self):
        oc = {"source": "opencode", "cwd": "/w", "session_id": "ses_1"}
        op = self.one("post-tool", dict(oc, tool_name="shell", tool_input={"command": "make"}, duration_ms=12))
        self.assertEqual((journal.describe(op), op["ms"]), ("$ make", 12))
        op = self.one("tool-failed", dict(oc, tool_name="shell", tool_input={"command": "ls /x"},
                                          error="Exit code 2\nls: cannot access '/x'"))
        self.assertEqual((op["d"]["exit"], journal.describe(op)), (2, "$ ls /x (exit 2)"))
        op = self.one("post-tool", dict(oc, tool_name="write", tool_input={"path": "a.txt", "content": "x\ny\n"},
                                        tool_response={"type": "create"}))
        self.assertEqual(op["d"], {"path": "/w/a.txt", "kind": "create", "add": 2})
        op = self.one("post-tool", dict(oc, tool_name="edit", tool_input={"path": "a.txt", "oldString": "x",
                                                                          "newString": "x\nz"}))
        self.assertEqual(op["d"], {"path": "/w/a.txt", "kind": "edit", "add": 2, "del": 1})
        self.assertEqual(self.one("post-tool", dict(oc, tool_name="read", tool_input={"path": "a.txt"}))["d"],
                         {"path": "/w/a.txt"})
        # the pcctl tools, called directly or through Code Mode, are the daemon's to record
        self.assertEqual(activity.from_hook("post-tool", dict(oc, tool_name="pc_click", tool_input={"x": 1})), [])
        code = {"code": "return await tools.pc.screenshot({monitor: 1});"}
        self.assertEqual(activity.from_hook("post-tool", dict(oc, tool_name="execute", tool_input=code)), [])
        mixed = {"code": "const r = await search({query: 'pc'}); return r.items;"}
        self.assertEqual(journal.describe(self.one("post-tool", dict(oc, tool_name="execute", tool_input=mixed))),
                         "tool execute const r = await search({query: 'pc'}); return r.items;")
        other = {"code": "await tools.pc.perf(); return await tools.github.list();"}
        self.assertEqual(self.one("post-tool", dict(oc, tool_name="execute", tool_input=other))["op"], "tool")
        # a tool called pc_something elsewhere is not ours
        self.assertEqual(self.one("post-tool", {"tool_name": "pc_builder", "tool_input": {}})["op"], "tool")

    def test_garbage_never_raises(self):
        for event in activity.EVENTS + ("unknown",):
            for data in (None, {}, {"tool_name": 5, "tool_input": "x"}, {"tool_name": "Bash", "tool_input": None},
                         {"prompt": None, "error": 3, "duration_ms": "soon"}):
                activity.from_hook(event, data)

    def test_entry_and_categories(self):
        op = activity.from_hook("post-tool", bash("true", duration_ms=2000))[0]
        e = activity.make_entry(op, CLAUDE, client="hook:s1", session="s1", cwd="/work", now=1000.0)
        self.assertEqual((e["t"], e["agent"], e["key"], e["cwd"], e["session"], e["ms"]),
                         (998.0, "claude", "claude:100", "/work", "s1", 2000))
        self.assertIsNotNone(journal.parse_line(__import__("json").dumps(e)))
        kinds = {"shell": "shell", "edit": "file", "read": "look", "screenshot": "look", "click": "desktop",
                 "prompt": "agent", "turn_end": "agent", "tool": "other", "subagent": "other", "type": "desktop"}
        for op_name, kind in kinds.items():
            self.assertEqual(journal.category({"op": op_name}), kind, op_name)


def entry(who, event, data, t, **kw):
    return [activity.make_entry(op, who, session="s", cwd="/work", now=t + (op.get("ms") or 0) / 1000)
            for op in activity.from_hook(event, data, **kw)]


class LiveState(unittest.TestCase):
    def setUp(self):
        self.now = 1000.0
        self.procs = {"claude:100": {"kind": "claude", "key": "claude:100", "pid": 100, "parent": None,
                                     "cwd": "/home/me", "started": 900.0}}
        self.t = agents.Tracker(scan=lambda known=(): dict(self.procs), clock=lambda: self.now, scan_every=0)

    def feed(self, who, event, data, t):
        for e in entry(who, event, data, t):
            self.t.apply(e)

    def agent(self, key="claude:100"):
        return next(a for a in self.t.snapshot()["agents"] if a["key"] == key)

    def test_a_running_agent_is_listed_before_it_says_anything(self):
        a = self.agent()
        self.assertEqual((a["state"], a["alive"], a["cwd"], a["started"]), ("unknown", True, "/home/me", 900.0))

    def test_a_turn_from_prompt_to_stop(self):
        self.feed(CLAUDE, "prompt", {"prompt": "fix the test"}, 1000)
        a = self.agent()
        self.assertEqual((a["state"], a["prompt"], a["turn_t"], a["cwd"]), ("working", "fix the test", 1000, "/work"))
        self.t.begin(CLAUDE, "shell", "$ npm test", call="c1", t=1001)
        self.assertEqual(self.agent()["current"], {"op": "shell", "text": "$ npm test", "t": 1001})
        self.t.finish(CLAUDE, "c1", t=1003)
        self.feed(CLAUDE, "tool-failed", bash("npm test", error="Exit code 1", duration_ms=2000), 1001)
        a = self.agent()
        self.assertIsNone(a["current"])
        self.assertEqual((a["last"]["text"], a["last"]["err"], a["last"]["t"]), ("$ npm test (exit 1)", True, 1003.0))
        self.assertEqual((a["counts"]["shell"], a["counts"]["errors"]), (1, 1))
        self.feed(CLAUDE, "stop", {"last_assistant_message": "done"}, 1010)
        a = self.agent()
        self.assertEqual((a["state"], a["state_t"]), ("idle", 1010))

    def test_parallel_calls_show_the_latest_still_running(self):
        self.t.begin(CLAUDE, "read", "read a", call="a", t=1000)
        self.t.begin(CLAUDE, "read", "read b", call="b", t=1001)
        self.assertEqual(self.agent()["current"]["text"], "read b")
        self.t.finish(CLAUDE, "b")
        self.assertEqual(self.agent()["current"]["text"], "read a")
        self.t.finish(CLAUDE, "a")
        self.assertIsNone(self.agent()["current"])

    def test_a_prompt_in_the_middle_of_a_turn_keeps_the_running_call(self):
        self.feed(CLAUDE, "prompt", {"prompt": "build it"}, 1000)
        self.t.begin(CLAUDE, "shell", "$ make", call="c1", t=1001)
        self.feed(CLAUDE, "prompt", {"prompt": "and run the tests"}, 1005)
        a = self.agent()
        self.assertEqual((a["prompt"], a["current"]["text"], a["state"]), ("and run the tests", "$ make", "working"))
        self.now += 7 * 3600                                 # nobody ever reported its end
        self.assertIsNone(self.agent()["current"])

    def test_a_task_result_does_not_replace_what_the_user_asked(self):
        self.feed(CLAUDE, "prompt", {"prompt": "build it"}, 1000)
        self.feed(CLAUDE, "stop", {}, 1010)
        self.feed(CLAUDE, "prompt", {"prompt": "<task-notification><summary>build done</summary></task-notification>"}, 1100)
        a = self.agent()
        self.assertEqual((a["prompt"], a["turn_t"], a["state"]), ("build it", 1000, "working"))

    def test_waiting_for_the_user_and_back_to_work(self):
        self.feed(CLAUDE, "prompt", {"prompt": "go"}, 1000)
        self.feed(CLAUDE, "notify", {"message": "needs permission", "notification_type": "permission_prompt"}, 1005)
        a = self.agent()
        self.assertEqual((a["state"], a["waiting"]), ("waiting", "needs permission"))
        self.t.begin(CLAUDE, "shell", "$ rm x", call="c", t=1009)
        a = self.agent()
        self.assertEqual((a["state"], a["waiting"]), ("working", None))

    def test_idle_reminder_is_not_a_block(self):
        self.feed(CLAUDE, "stop", {}, 1000)
        self.feed(CLAUDE, "notify", {"message": "waiting for input", "notification_type": "idle_prompt"}, 1060)
        self.assertEqual(self.agent()["state"], "idle")

    def test_model_and_session_come_with_any_event(self):
        self.feed(CLAUDE, "prompt", {"prompt": "x"}, 1000)
        self.t.about(CLAUDE, model="fable", session="s9")
        self.t.about({"kind": "codex", "key": "codex:404"}, model="ignored")      # unknown agents are not created
        a = self.agent()
        self.assertEqual((a["model"], a["session"]), ("fable", "s9"))
        self.assertEqual(len(self.t.snapshot()["agents"]), 1)

    def test_desktop_use_counts_and_flag(self):
        self.t.apply({"t": 1000.0, "agent": "claude", "key": "claude:100", "op": "click", "d": {"x": 1, "y": 2}})
        self.t.apply({"t": 1001.0, "agent": "claude", "key": "claude:100", "op": "screenshot", "d": {}})
        a = next(x for x in self.t.snapshot(desktop={"claude:100"})["agents"] if x["key"] == "claude:100")
        self.assertEqual((a["counts"]["desktop"], a["counts"]["look"], a["desktop"]), (1, 1, True))
        self.assertFalse(self.agent()["desktop"])

    def test_manual_commands_are_not_agents(self):
        self.t.apply({"t": 1000.0, "op": "click", "d": {}})
        self.assertEqual([a["key"] for a in self.t.snapshot()["agents"]], ["claude:100"])

    def test_an_agent_that_exits_is_shown_for_a_while_then_forgotten(self):
        self.procs["codex:200"] = {"kind": "codex", "key": "codex:200", "pid": 200, "parent": "claude:100",
                                   "cwd": "/work", "started": 990.0}
        self.feed(CODEX, "prompt", {"prompt": "build"}, 1000)
        self.assertEqual(self.agent("codex:200")["parent"], "claude:100")
        del self.procs["codex:200"]
        self.assertFalse(self.agent("codex:200")["alive"])
        self.now += 60
        self.assertFalse(self.agent("codex:200")["alive"])
        self.now += 100
        self.assertEqual([a["key"] for a in self.t.snapshot()["agents"]], ["claude:100"])

    def test_a_silent_process_that_exits_is_forgotten_at_once(self):
        self.procs["codex:77"] = {"kind": "codex", "key": "codex:77", "pid": 77}
        self.assertEqual(len(self.t.snapshot()["agents"]), 2)
        del self.procs["codex:77"]
        self.assertEqual([a["key"] for a in self.t.snapshot()["agents"]], ["claude:100"])

    def test_order_waiting_working_idle_then_exited(self):
        for pid in (1, 2, 3):
            self.procs[f"codex:{pid}"] = {"kind": "codex", "key": f"codex:{pid}", "pid": pid}
        self.feed({"kind": "codex", "key": "codex:1"}, "stop", {}, 1000)
        self.feed({"kind": "codex", "key": "codex:2"}, "prompt", {"prompt": "x"}, 1000)
        self.feed({"kind": "codex", "key": "codex:3"}, "notify", {"message": "?", "notification_type": "permission_prompt"}, 1000)
        self.feed({"kind": "codex", "key": "codex:9"}, "prompt", {"prompt": "gone"}, 1000)
        keys = [a["key"] for a in self.t.snapshot()["agents"]]
        self.assertEqual(keys, ["codex:3", "codex:2", "codex:1", "claude:100", "codex:9"])

    def test_seed_keeps_only_what_is_still_running(self):
        old = entry(CLAUDE, "prompt", {"prompt": "earlier"}, 910) + entry(CODEX, "prompt", {"prompt": "gone"}, 920)
        old += entry({"kind": "claude", "key": "claude:300"}, "prompt", {"prompt": "reused pid"}, 100)
        self.procs["claude:300"] = {"kind": "claude", "key": "claude:300", "pid": 300, "started": 800.0}
        self.t.begin(CLAUDE, "shell", "$ x", call="c", t=915)
        self.now = 1200.0
        self.t.seed(old)
        agents_now = {a["key"]: a for a in self.t.snapshot()["agents"]}
        self.assertEqual(sorted(agents_now), ["claude:100", "claude:300"])
        self.assertEqual(agents_now["claude:300"]["state"], "unknown")        # a new process with an old pid
        self.assertEqual((agents_now["claude:100"]["prompt"], agents_now["claude:100"]["current"]), ("earlier", None))
        self.assertEqual(agents_now["claude:100"]["state"], "unknown")        # too long ago to call it working

    def test_text_output(self):
        self.assertEqual(agents.format_snapshot({"agents": [], "now": 0}), "No agent is running.")
        self.feed(CLAUDE, "prompt", {"prompt": "fix the test"}, 990)
        self.t.begin(CLAUDE, "shell", "$ npm test", call="c1", t=995)
        text = agents.format_snapshot(self.t.snapshot())
        for part in ("claude:100", "working for 10 s", "now   $ npm test  (5 s)", "task  fix the test", "/work"):
            self.assertIn(part, text)


if __name__ == "__main__":
    unittest.main()
