"""The monitor's copy of the sandbox's records only grows, and says when a source was cut or removed."""

import json
import time
import os
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "sandbox/image/lib"))
from sandboxd.monitor import Config, Monitor
from sandboxd.monitor.agent_usage import AgentUsage, poll_agents
from sandboxd.monitor.context import event
from sandboxd.monitor.limits import limits_summary, limits_text
from sandboxd.monitor.machines import Workers, poll_workers
from sandboxd.monitor.sessions import Sessions, poll_sessions
from sandboxd.monitor.tails import Tail, poll_tail
from sandboxd.monitor.tokens import agent_summary
from sandboxd.monitor.usage import usage_summary, usage_text
from sandboxd.monitor.videos import Videos, poll_videos


def load(src, store):
    return Monitor(
        Config.from_env(
            {**os.environ, "SANDBOX_MONITOR_SOURCE": src, "SANDBOX_MONITOR_STORE": store, "PCCTL_ROOT": ROOT}
        )
    )


class MonitorTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.src, self.store = os.path.join(self.tmp, "home"), os.path.join(self.tmp, "store")
        os.makedirs(os.path.join(self.src, "Videos", "pcctl", "watch"))
        os.makedirs(self.store)
        self.m = load(self.src, self.store)
        self.log = os.path.join(self.src, "activity.jsonl")

    def copied(self, name="journal"):
        folder = os.path.join(self.store, name)
        return "".join(open(os.path.join(folder, n)).read() for n in sorted(os.listdir(folder)) if n.endswith(".jsonl"))

    def events(self):
        try:
            return [json.loads(x)["event"] for x in open(os.path.join(self.store, "events.jsonl"))]
        except OSError:
            return []

    def test_partial_line_survives_restart(self) -> None:
        from pathlib import Path

        path = Path(self.log)
        path.write_bytes(b'{"n": 1}\n{"n":')
        tail = Tail(self.m, "journal", path)
        poll_tail(tail)
        poll_tail(tail)
        tail.f.close()
        self.assertEqual(self.copied(), '{"n": 1}\n')
        with path.open("ab") as stream:
            stream.write(b" 2}\n")
        resumed = Tail(self.m, "journal", path)
        self.addCleanup(resumed.f.close)
        poll_tail(resumed)
        self.assertEqual(self.copied(), '{"n": 1}\n{"n": 2}\n')

    def test_lines_survive_rotation_truncation_and_removal(self):
        t = Tail(self.m, "journal", self.log)
        with open(self.log, "w") as f:
            f.write('{"n": 1}\n{"n": 2}\n{"n": 3')  # the third line is not finished yet
        poll_tail(t)
        poll_tail(t)
        self.assertEqual(self.copied(), '{"n": 1}\n{"n": 2}\n')
        with open(self.log, "a") as f:
            f.write("}\n")
        poll_tail(t)
        self.assertEqual(self.copied().count("\n"), 3)
        os.replace(self.log, self.log + ".1")  # rotation: a new file takes the name
        with open(self.log, "w") as f:
            f.write('{"n": 4}\n')
        poll_tail(t)
        poll_tail(t)
        self.assertIn('{"n": 4}', self.copied())
        self.assertEqual(self.events(), [])
        with open(self.log, "w") as f:  # rewritten shorter: history "cleaned up"
            f.write("{}\n")
        poll_tail(t)
        poll_tail(t)
        self.assertIn("source_truncated", self.events())
        os.unlink(self.log)
        os.unlink(self.log + ".1")  # and then deleted outright
        poll_tail(t)
        self.assertIn("source_removed", self.events())
        for n in (1, 2, 3, 4):  # everything that was ever written is still here
            self.assertIn(f'{{"n": {n}}}', self.copied())

    def test_restart_does_not_copy_twice(self):
        with open(self.log, "w") as f:
            f.write('{"n": 1}\n')
        t = Tail(self.m, "journal", self.log)
        poll_tail(t)
        poll_tail(t)
        t2 = Tail(self.m, "journal", self.log)  # the monitor container restarted
        with open(self.log, "a") as f:
            f.write('{"n": 2}\n')
        poll_tail(t2)
        poll_tail(t2)
        self.assertEqual(self.copied(), '{"n": 1}\n{"n": 2}\n')

    def test_videos_are_kept_when_the_original_goes(self):
        v = Videos(self.m)
        seg = os.path.join(self.src, "Videos", "pcctl", "watch", "watch-1.mp4")
        with open(seg, "wb") as f:
            f.write(b"x" * 1000)
        poll_videos(v)
        kept = os.path.join(self.store, "videos", "watch", "watch-1.mp4")
        self.assertEqual(os.path.getsize(kept), 1000)
        self.assertTrue(v.alive)
        os.unlink(seg)
        poll_videos(v)
        self.assertEqual(os.path.getsize(kept), 1000)
        self.assertIn("video_removed_while_recording", self.events())
        self.assertIn("screen_recording_silent", self.events())


if __name__ == "__main__":
    unittest.main()


class UsageTest(unittest.TestCase):
    """Token use of the agents and the sandbox's resource samples, as the monitor reports them."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.src, self.store = os.path.join(self.tmp, "home"), os.path.join(self.tmp, "store")
        os.makedirs(self.store)
        prices = os.path.join(self.tmp, "prices.json")
        with open(prices, "w") as f:
            json.dump(
                {
                    "claude-opus-5-5": {
                        "input": 4,
                        "output": 20,
                        "cache_read": 0.2,
                        "cache_write_5m": 5,
                        "cache_write_1h": 8,
                    }
                },
                f,
            )
        os.environ["SANDBOX_PRICES"] = prices
        self.addCleanup(os.environ.pop, "SANDBOX_PRICES", None)
        self.m = load(self.src, self.store)

    def write(self, rel, lines, mode="a"):
        path = os.path.join(self.src, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, mode) as f:
            f.write("".join(json.dumps(x) + "\n" for x in lines))

    def test_claude_requests_counted_once_and_priced(self):
        usage = {
            "input_tokens": 1000,
            "cache_read_input_tokens": 50000,
            "cache_creation_input_tokens": 3000,
            "cache_creation": {"ephemeral_1h_input_tokens": 2000},
            "output_tokens": 500,
        }
        msg = lambda mid, kind: {
            "type": "assistant",
            "sessionId": "s1",
            "timestamp": "2026-11-30T13:00:00.000Z",
            "message": {"id": mid, "model": "claude-opus-5-5", "usage": usage, "content": [{"type": kind}]},
        }
        rel = ".claude/projects/-home-agent-work/s1.jsonl"
        self.write(rel, [{"type": "user", "message": {"content": "hi"}}, msg("m1", "thinking"), msg("m1", "text")])
        a = AgentUsage(self.m)
        poll_agents(a)
        self.write(rel, [msg("m1", "tool_use"), msg("m2", "text")])  # m1 again (one line per block), then m2
        poll_agents(a)
        rows, _ = agent_summary(self.m, None, None)
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual(
            (r["agent"], r["requests"], r["input"], r["cache_read"], r["cache_write"], r["output"]),
            ("claude", 2, 2000, 100000, 6000, 1000),
        )
        one = (1000 * 4 + 500 * 20 + 50000 * 0.2 + 1000 * 5 + 2000 * 8) / 1e6
        self.assertAlmostEqual(r["cost_usd"], round(2 * one, 4))
        a2 = AgentUsage(self.m)  # restart: nothing counted twice
        poll_agents(a2)
        self.assertEqual(agent_summary(self.m, None, None)[0][0]["requests"], 2)

    def test_codex_counts_differences_of_totals_and_keeps_plan_limits(self):
        tc = lambda total, inp, cached, out: {
            "type": "event_msg",
            "timestamp": "2026-11-30T13:05:00Z",
            "payload": {
                "type": "token_count",
                "info": {
                    "total_token_usage": {
                        "input_tokens": inp,
                        "cached_input_tokens": cached,
                        "output_tokens": out,
                        "total_tokens": total,
                    }
                },
                "rate_limits": {"primary": {"used_percent": 12.0, "window_minutes": 300}},
            },
        }
        self.write(
            ".codex/sessions/2026/11/30/rollout-x.jsonl",
            [
                {"type": "session_meta", "payload": {"id": "c1"}},
                {"type": "turn_context", "payload": {"model": "gpt-test"}},
                tc(1100, 1000, 800, 100),
                tc(1100, 1000, 800, 100),
                tc(3300, 3000, 2500, 300),
            ],
        )
        poll_agents(AgentUsage(self.m))
        rows, limits = agent_summary(self.m, None, None)
        r = rows[0]
        self.assertEqual(
            (r["agent"], r["session"], r["model"], r["requests"], r["input"], r["cache_read"], r["output"]),
            ("codex", "c1", "gpt-test", 2, 500, 2500, 300),
        )
        self.assertIsNone(r["cost_usd"])  # no price for that model
        self.assertEqual(limits["codex"]["primary"]["used_pct"], 12.0)

    def test_usage_summary_of_samples(self):
        t0 = 1796040000.0
        samples = [
            {
                "t": t0 + 5 * i,
                "dt": 5,
                "cpus": 4,
                "cpu_pct": 25.0 * (i % 2),
                "cpu_cores": 1.0 * (i % 2),
                "mem": 10**9 * (1 + i),
                "mem_limit": 8 * 10**9,
                "io_r": 1000,
                "io_w": 2000,
                "net_rx": 500,
                "net_tx": 100,
                "pids": 30 + i,
                "top": [{"pid": 7, "name": "blender", "cpu": 100.0, "rss": 2 * 10**9}],
            }
            for i in range(4)
        ]
        samples[-1]["home"], samples[-1]["home_free"] = 3 * 10**9, 10**11
        os.makedirs(os.path.join(self.store, "usage"))
        with open(os.path.join(self.store, "usage", "usage-20261130.jsonl"), "w") as f:
            f.write("".join(json.dumps(s) + "\n" for s in samples))
        u = usage_summary(self.m, None, None, step=10)
        self.assertEqual(u["samples"], 4)
        self.assertEqual(u["cpu_pct"], {"avg": 12.5, "max": 25.0})
        self.assertEqual(u["mem"]["max"], 4 * 10**9)
        self.assertEqual((u["io"]["read"], u["net"]["sent"], u["pids_max"]), (4000, 400, 33))
        self.assertEqual(u["programs"][0]["name"], "blender")
        self.assertEqual(u["programs"][0]["cpu_s"], 20.0)
        self.assertEqual(u["home"]["bytes"], 3 * 10**9)
        self.assertGreaterEqual(len(u["series"]), 2)
        text = usage_text(self.m, u, None, None)
        self.assertIn("CPU        avg 12.5%", text)
        self.assertIn("blender", text)


class SessionsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.src, self.store = os.path.join(self.tmp, "home"), os.path.join(self.tmp, "store")
        os.makedirs(self.store)
        os.environ["SANDBOX_MONITOR_SESSIONS"] = os.path.join(self.tmp, "sessions")
        self.addCleanup(os.environ.pop, "SANDBOX_MONITOR_SESSIONS", None)
        self.m = load(self.src, self.store)

    def test_session_folder_copied_and_completed_with_its_own_journal(self):
        sid = "1b4e28ba-2fa1-41d2-883f-0016d3cca427"
        t = 1796040000.0
        d = os.path.join(self.src, ".local/state/pcctl/sessions", sid)
        os.makedirs(os.path.join(d, "screenshot"))
        os.makedirs(os.path.join(d, "messages"))
        os.makedirs(os.path.join(d, "input"))  # empty: must still be there in the copy
        json.dump(
            {"id": sid, "started": t, "last": t + 30, "client": {"name": "claude-code"}, "calls": 2, "started_at": "x"},
            open(os.path.join(d, "session.json"), "w"),
        )
        open(os.path.join(d, "messages", "transcript.md"), "w").write("# Session\n")
        open(os.path.join(d, "screenshot", "0001-screenshot.png"), "wb").write(b"\x89PNG")
        os.makedirs(os.path.join(self.store, "journal"))
        with open(os.path.join(self.store, "journal", "journal-20261130.jsonl"), "w") as f:
            for key, op in ((f"claude:remote-{sid[:8]}", "click"), ("codex:remote-00000000", "type")):
                f.write(json.dumps({"t": t + 10, "key": key, "agent": key.split(":")[0], "op": op, "d": {}}) + "\n")
        poll_sessions(Sessions(self.m))
        out = os.path.join(self.tmp, "sessions", sid)
        self.assertEqual(open(os.path.join(out, "messages", "transcript.md")).read(), "# Session\n")
        self.assertTrue(os.path.exists(os.path.join(out, "screenshot", "0001-screenshot.png")))
        self.assertTrue(os.path.isdir(os.path.join(out, "input")))
        log = open(os.path.join(out, "log", "journal.log")).read()
        self.assertIn("click", log)
        self.assertNotIn("type", log)  # another session's entry is not in this one
        self.assertTrue(os.path.exists(os.path.join(out, "log", "usage.txt")))
        self.assertEqual(json.load(open(os.path.join(out, "monitor.json")))["video"], "none")  # no recording here
        os.unlink(os.path.join(d, "messages", "transcript.md"))  # removed in the sandbox: the copy stays
        poll_sessions(Sessions(self.m))
        self.assertTrue(os.path.exists(os.path.join(out, "messages", "transcript.md")))

    def test_tokens_of_the_next_session_are_not_counted(self):
        sid = "3b4e28ba-2fa1-41d2-883f-0016d3cca427"
        t = 1796040000.0
        d = os.path.join(self.src, ".local/state/pcctl/sessions", sid)
        os.makedirs(d)
        json.dump({"id": sid, "started": t, "last": t + 30, "calls": 1}, open(os.path.join(d, "session.json"), "w"))
        os.makedirs(os.path.join(self.store, "agents"))
        with open(os.path.join(self.store, "agents", "agents-20261130.jsonl"), "w") as f:
            f.write(
                json.dumps({"t": t + 10, "agent": "codex", "model": "gpt-6.2-sol", "input": 100, "output": 5}) + "\n"
            )
            f.write(
                json.dumps({"t": t + 33, "agent": "claude", "model": "claude-opus-5-5", "input": 7, "output": 1}) + "\n"
            )
        poll_sessions(Sessions(self.m))
        text = open(os.path.join(self.tmp, "sessions", sid, "log", "usage.txt")).read()
        self.assertIn("gpt-6.2-sol", text)
        self.assertNotIn("claude-opus-5-5", text)  # 3 s after the session's last call: another session

    def test_session_with_a_call_in_progress_is_not_completed(self):
        sid = "2b4e28ba-2fa1-41d2-883f-0016d3cca427"
        t = time.time() - 600  # quiet for 10 minutes, but a task is running
        d = os.path.join(self.src, ".local/state/pcctl/sessions", sid)
        os.makedirs(d)
        meta = {"id": sid, "started": t, "last": t, "busy": 1, "busy_since": t, "calls": 0}
        json.dump(meta, open(os.path.join(d, "session.json"), "w"))
        poll_sessions(Sessions(self.m))
        out = os.path.join(self.tmp, "sessions", sid)
        self.assertFalse(os.path.exists(os.path.join(out, "monitor.json")))
        meta.update(busy=0, busy_since=None, last=t + 300, calls=1)  # the task answered
        json.dump(meta, open(os.path.join(d, "session.json"), "w"))
        poll_sessions(Sessions(self.m))
        self.assertEqual(json.load(open(os.path.join(out, "monitor.json")))["for_last"], t + 300)


class TaskContainersTest(unittest.TestCase):
    """A task runs in a container of its own: the session waits for it and gets its records, not another's."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.src, self.store = os.path.join(self.tmp, "home"), os.path.join(self.tmp, "store")
        self.workers = os.path.join(self.tmp, "workers")
        os.makedirs(self.store)
        os.environ["SANDBOX_MONITOR_SESSIONS"] = os.path.join(self.tmp, "sessions")
        os.environ["SANDBOX_MONITOR_WORKERS"] = self.workers
        self.addCleanup(os.environ.pop, "SANDBOX_MONITOR_SESSIONS", None)
        self.addCleanup(os.environ.pop, "SANDBOX_MONITOR_WORKERS", None)
        self.m = load(self.src, self.store)

    def worker(self, tid, t, model, removed=None):
        home = os.path.join(self.workers, tid)
        os.makedirs(os.path.join(home, ".local/state/pcctl"))
        os.makedirs(os.path.join(home, ".local/state/sandbox"))
        os.makedirs(os.path.join(home, ".claude/projects/x"), exist_ok=True)
        with open(os.path.join(home, ".local/state/pcctl/activity.jsonl"), "w") as f:
            f.write(
                json.dumps(
                    {"t": t + 5, "key": "claude:abc", "agent": "claude", "op": "shell", "d": {"cmd": f"blender {tid}"}}
                )
                + "\n"
            )
        with open(os.path.join(home, ".local/state/sandbox/exec.jsonl"), "w") as f:
            f.write(json.dumps({"t": t + 6, "pid": 7, "ppid": 1, "cwd": "/", "cmd": f"ffmpeg-{tid}"}) + "\n")
        with open(os.path.join(home, ".claude/projects/x/s.jsonl"), "w") as f:
            from datetime import datetime, timezone

            iso = datetime.fromtimestamp(t + 10, timezone.utc).isoformat()
            f.write(
                json.dumps(
                    {
                        "type": "assistant",
                        "timestamp": iso,
                        "sessionId": "s",
                        "message": {"id": "m1", "model": model, "usage": {"input_tokens": 3, "output_tokens": 2}},
                    }
                )
                + "\n"
            )
        os.makedirs(os.path.join(home, "Videos/pcctl/terminal"))
        with open(os.path.join(home, "Videos/pcctl/terminal", f"{tid}-turn1.cast"), "w") as f:
            f.write(
                json.dumps({"version": 2, "width": 120, "height": 40})
                + "\n"
                + json.dumps([0.5, "o", f"\x1b[1mworking on {tid}\x1b[0m\r\n"])
                + "\n"
            )
        os.makedirs(os.path.join(self.workers, ".launcher"), exist_ok=True)
        st = {"task": tid, "starts": [t], "container": f"sandbox-task-{tid[2:]}"}
        if removed:
            st["removed"] = removed
        json.dump(st, open(os.path.join(self.workers, ".launcher", tid + ".json"), "w"))

    def test_session_waits_for_its_container_and_gets_its_records_only(self):
        t = float(int(time.time()) - 900)
        mine, other = "t-20261130-100000-aaaa", "t-20261130-100001-bbbb"
        self.worker(mine, t, "claude-opus-5-5")
        self.worker(other, t, "gpt-6.2-sol", removed=t + 100)
        sid = "4b4e28ba-2fa1-41d2-883f-0016d3cca427"
        d = os.path.join(self.src, ".local/state/pcctl/sessions", sid)
        os.makedirs(os.path.join(d, "log"))
        json.dump(
            {"id": sid, "started": t, "last": t + 30, "calls": 1, "tools": {"task": 1}},
            open(os.path.join(d, "session.json"), "w"),
        )
        with open(os.path.join(d, "log", "transcript.jsonl"), "w") as f:
            f.write(
                json.dumps(
                    {
                        "n": 1,
                        "tool": "task",
                        "args": {"action": "start"},
                        "result": [{"type": "text", "text": f"Task {mine} · claude · answer"}],
                    }
                )
                + "\n"
            )
        w = Workers(self.m)
        for n in range(1, 12):
            poll_workers(w, n)
        poll_sessions(Sessions(self.m))
        out = os.path.join(self.tmp, "sessions", sid)
        self.assertFalse(os.path.exists(os.path.join(out, "monitor.json")))  # its container still exists
        st = json.load(open(os.path.join(self.workers, ".launcher", mine + ".json")))
        st["removed"] = t + 200
        json.dump(st, open(os.path.join(self.workers, ".launcher", mine + ".json"), "w"))
        poll_sessions(Sessions(self.m))
        done = json.load(open(os.path.join(out, "monitor.json")))
        self.assertEqual(done["tasks"], [mine])
        self.assertEqual(done["for_last"], t + 200)
        journal_log = open(os.path.join(out, "log", "journal.log")).read()
        exec_log = open(os.path.join(out, "log", "exec.log")).read()
        usage = open(os.path.join(out, "log", "usage.txt")).read()
        self.assertIn(f"blender {mine}", journal_log)
        self.assertNotIn(other, journal_log)
        self.assertIn(f"ffmpeg-{mine}", exec_log)
        self.assertNotIn(f"ffmpeg-{other}", exec_log)
        self.assertIn("claude-opus-5-5", usage)
        self.assertNotIn("gpt-6.2-sol", usage)  # the task running beside it in another container
        self.assertNotIn("own container (gateway", usage)  # no desktop tools: no section for the sandbox
        term = os.path.join(out, "terminal")  # the task's terminal recording, three ways
        self.assertEqual(sorted(os.listdir(term)), [f"{mine}-turn1.cast", f"{mine}.html", f"{mine}.txt"])
        self.assertEqual(open(os.path.join(term, f"{mine}.txt")).read(), f"working on {mine}\n")
        self.assertIn("AsciinemaPlayer.create", open(os.path.join(term, f"{mine}.html")).read())

    def test_a_session_with_its_own_container_takes_its_records_from_there(self):
        t = float(int(time.time()) - 900)
        sid = "5b4e28ba-2fa1-41d2-883f-0016d3cca427"
        self.worker("s-" + sid, t, "claude-opus-5-5")
        d = os.path.join(self.src, ".local/state/pcctl/sessions", sid)
        os.makedirs(os.path.join(d, "log"))
        json.dump(
            {"id": sid, "started": t, "last": t + 30, "calls": 2, "tools": {"shell": 2}},
            open(os.path.join(d, "session.json"), "w"),
        )
        os.makedirs(os.path.join(self.store, "journal"))
        with open(
            os.path.join(self.store, "journal", time.strftime("journal-%Y%m%d.jsonl", time.localtime(t))), "w"
        ) as f:
            f.write(
                json.dumps(
                    {
                        "t": t + 6,
                        "key": f"other:remote-{sid[:8]}",
                        "agent": "other",
                        "op": "shell",
                        "d": {"cmd": "on-the-sandbox"},
                    }
                )
                + "\n"
            )
        w = Workers(self.m)
        for n in range(1, 12):
            poll_workers(w, n)
        poll_sessions(Sessions(self.m))
        out = os.path.join(self.tmp, "sessions", sid)
        journal_log = open(os.path.join(out, "log", "journal.log")).read()
        self.assertIn(f"blender s-{sid}", journal_log)  # what happened in the session's container
        self.assertNotIn("on-the-sandbox", journal_log)
        self.assertIn(f"ffmpeg-s-{sid}", open(os.path.join(out, "log", "exec.log")).read())
        usage = open(os.path.join(out, "log", "usage.txt")).read()
        self.assertIn("session's own container", usage)
        self.assertIn("claude-opus-5-5", usage)


class LimitsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.store = os.path.join(self.tmp, "store")
        for sub in ("limits", "agents"):
            os.makedirs(os.path.join(self.store, sub))
        self.m = load(os.path.join(self.tmp, "home"), self.store)

    def test_five_hour_and_weekly_windows_first_with_what_the_period_took(self):
        t = 1796040000.0
        with open(os.path.join(self.store, "limits", "limits-20261130.jsonl"), "w") as f:
            for dt, five, week in ((0, 20.0, 30.0), (600, 27.0, 33.0)):
                f.write(
                    json.dumps(
                        {
                            "t": t + dt,
                            "agent": "claude",
                            "source": "task",
                            "five_hour": {"used_pct": five, "resets_at": t + 9000},
                            "seven_day": {"used_pct": week, "resets_at": t + 400000},
                        }
                    )
                    + "\n"
                )
        with open(os.path.join(self.store, "agents", "agents-20261130.jsonl"), "w") as f:
            f.write(
                json.dumps(
                    {
                        "t": t + 300,
                        "agent": "codex",
                        "input": 1,
                        "output": 1,
                        "limits": {"primary": {"used_pct": 29.0, "window_min": 10080, "resets_at": t + 5e5}},
                    }
                )
                + "\n"
            )
        lim = limits_summary(self.m, t + 100, t + 700)  # the period starts after the first reading
        self.assertEqual(lim["claude"]["five_hour"]["used_pct"], 27.0)
        self.assertEqual(lim["claude"]["five_hour"]["period_used"], 7.0)
        self.assertEqual(lim["claude"]["seven_day"]["period_used"], 3.0)
        self.assertEqual(lim["codex"]["seven_day"]["used_pct"], 29.0)
        text = "\n".join(limits_text(lim))
        self.assertTrue(text.startswith("SUBSCRIPTION LIMITS"))
        self.assertIn("5 hours", text)
        self.assertIn("this period: +7%", text)
        u = usage_summary(self.m, t + 100, t + 700)
        self.assertTrue(usage_text(self.m, u, None, None).startswith("SUBSCRIPTION LIMITS"))


# The fixture's clock and paths are fixed logically; only inode numbers and the
# throw-away directory name are normalized. This golden was recorded with the
# original single-file monitor, using the same in-memory HTTP request harness.
FIXTURE_TIME = 1796040000.0
FIXTURE_SID = "1b4e28ba-2fa1-41d2-883f-0016d3cca427"
FIXTURE_TASK = "t-20261130-100000-aaaa"


def fixture_home(root):
    from pathlib import Path

    home, workers = root / "home", root / "workers"
    task = workers / FIXTURE_TASK
    t = FIXTURE_TIME - 900

    def put(path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        os.utime(path, (t, t))

    def line(path, *records):
        put(path, "".join(json.dumps(r) + "\n" for r in records))

    line(
        home / ".local/state/pcctl/activity.jsonl",
        {
            "t": t + 4,
            "agent": "claude",
            "key": "claude:remote-" + FIXTURE_SID[:8],
            "op": "shell",
            "d": {"cmd": "fixture gateway"},
        },
    )
    line(
        home / ".local/state/sandbox/exec.jsonl",
        {"t": t + 5, "pid": 2, "ppid": 1, "uid": 1000, "cwd": "/", "cmd": "fixture gateway"},
    )
    line(
        home / ".local/state/sandbox/usage.jsonl",
        {"t": t + 5, "dt": 5, "cpu_pct": 10, "mem": 4096, "mem_limit": 8192, "cpus": 2},
    )
    line(
        home / ".local/state/sandbox/limits.jsonl",
        {"t": t, "agent": "claude", "five_hour": {"used_pct": 12, "resets_at": t + 3600, "window_min": 300}},
    )
    line(
        task / ".local/state/pcctl/activity.jsonl",
        {"t": t + 10, "agent": "claude", "op": "shell", "key": "task", "d": {"cmd": "fixture task"}},
    )
    line(
        task / ".local/state/sandbox/exec.jsonl",
        {"t": t + 10, "pid": 7, "ppid": 1, "uid": 1000, "cwd": "/home/agent", "cmd": "fixture task"},
    )
    line(
        task / ".local/state/sandbox/usage.jsonl",
        {
            "t": t + 10,
            "dt": 5,
            "cpus": 4,
            "cpu_pct": 20,
            "cpu_cores": 0.8,
            "mem": 8192,
            "mem_limit": 16384,
            "io_r": 1024,
            "net_tx": 1024,
            "pids": 7,
            "top": [{"pid": 7, "name": "fixture", "cpu": 20, "rss": 4096, "cmd": "fixture task"}],
        },
    )
    line(
        task / ".local/state/sandbox/limits.jsonl",
        {
            "t": t + 40,
            "agent": "claude",
            "task": FIXTURE_TASK,
            "five_hour": {"used_pct": 15, "resets_at": t + 3600, "window_min": 300},
        },
    )
    from datetime import datetime, timezone

    line(
        task / ".claude/projects/example/session.jsonl",
        {
            "type": "assistant",
            "timestamp": datetime.fromtimestamp(t + 20, timezone.utc).isoformat(),
            "sessionId": "fixture",
            "message": {"id": "m1", "model": "claude-opus-5-5", "usage": {"input_tokens": 5, "output_tokens": 2}},
        },
    )
    put(
        task / "Videos/pcctl/terminal" / (FIXTURE_TASK + "-turn1.cast"),
        json.dumps({"version": 2, "width": 80, "height": 24})
        + "\n"
        + json.dumps([0.5, "o", "fixture output\r\n"])
        + "\n",
    )
    put(
        workers / ".launcher" / (FIXTURE_TASK + ".json"),
        json.dumps(
            {"task": FIXTURE_TASK, "starts": [t], "removed": t + 60, "container": "fixture-worker", "legacy": True}
        ),
    )
    session = home / ".local/state/pcctl/sessions" / FIXTURE_SID
    (session / "input").mkdir(parents=True)
    put(
        session / "session.json",
        json.dumps(
            {
                "id": FIXTURE_SID,
                "started": t,
                "last": t + 30,
                "calls": 1,
                "client": {"name": "fixture-client"},
                "started_at": "fixture-start",
                "last_at": "fixture-last",
                "tools": {"task": 1},
            }
        ),
    )
    line(
        session / "log/transcript.jsonl",
        {
            "n": 1,
            "tool": "task",
            "args": {"action": "start"},
            "result": [{"type": "text", "text": "Task " + FIXTURE_TASK}],
        },
    )
    put(session / "messages/transcript.md", "# Fixture\n")
    # A malformed line was already present in the old home.
    with (home / ".local/state/sandbox/usage.jsonl").open("a") as f:
        f.write("not-json\n")
    (root / "store").mkdir()
    return {
        "SANDBOX_MONITOR_SOURCE": str(home),
        "SANDBOX_MONITOR_STORE": str(root / "store"),
        "SANDBOX_MONITOR_WORKERS": str(workers),
        "SANDBOX_MONITOR_SESSIONS": str(root / "sessions"),
        "SANDBOX_DESKTOP": "0",
        "SANDBOX_PRICES": str(Path(ROOT) / "sandbox/image/share/prices.json"),
        "PCCTL_ROOT": ROOT,
        "TZ": "UTC",
    }


def fixture_snapshot(root, monitor, tail, videos, agents, workers, sessions, handler):
    import email.message
    import io

    home = root / "home"
    for name, rel in {
        "journal": ".local/state/pcctl/activity.jsonl",
        "exec": ".local/state/sandbox/exec.jsonl",
        "usage": ".local/state/sandbox/usage.jsonl",
        "limits": ".local/state/sandbox/limits.jsonl",
    }.items():
        t = tail(name, str(home / rel))
        poll_tail(t)
        poll_tail(t)
        if t.f:
            t.f.close()
    poll_videos(videos())
    poll_agents(agents())
    w = workers()
    for n in range(1, 31):
        poll_workers(w, n)
    for m in w.machines.values():
        for t in m.tails:
            if t.f:
                t.f.close()
    poll_sessions(sessions())
    event(monitor, "fixture_event", sample=True)

    def http(path, method="GET", key=True, headers=None):
        h = object.__new__(handler)
        h.path = path
        h.command = method
        h.request_version = "HTTP/1.1"
        h.requestline = f"{method} {path} HTTP/1.1"
        h.client_address = ("192.0.2.1", 12345)
        h.close_connection = False
        h.headers = email.message.Message()
        if key:
            h.headers["Authorization"] = "Bearer fixture-key-00000000001"
        for k, v in (headers or {}).items():
            h.headers[k] = v
        h.wfile = io.BytesIO()
        h.rfile = io.BytesIO()
        getattr(h, "do_" + method)()
        raw = h.wfile.getvalue().decode("utf-8")
        head, sep, body = raw.partition("\r\n\r\n")
        if str(root) in body:
            # Validate the real Content-Length before normalizing the temporary path
            # (different CI environments can choose a different length for TMPDIR).
            import re

            assert f"Content-Length: {len(body.encode())}\r\n" in head + "\r\n"
            body = body.replace(str(root), "<fixture>")
            head = re.sub(r"Content-Length: \d+", f"Content-Length: {len(body.encode())}", head)
        return head + sep + body

    paths = [
        "/healthz",
        "/monitor/status",
        "/monitor/log",
        "/monitor/log?format=json",
        "/monitor/log?grep=task",
        "/monitor/exec",
        "/monitor/exec?format=json",
        "/monitor/events",
        "/monitor/usage",
        "/monitor/usage?format=json&step=10",
        "/monitor/limits",
        "/monitor/limits?format=json",
        "/monitor/usage/agents",
        "/monitor/usage/agents?by=model&format=json",
        "/monitor/sessions",
        "/monitor/sessions/" + FIXTURE_SID,
        "/monitor/sessions/" + FIXTURE_SID + "/terminal/" + FIXTURE_TASK + ".txt",
        "/monitor/recordings",
        "/monitor/recordings/missing.mp4",
        "/monitor/usage?step=bad",
        "/monitor/log?limit=bad",
        "/monitor/missing",
    ]
    answers = {path: http(path) for path in paths}
    answers["unauthorized"] = http("/monitor/status", key=False)
    answers["readonly"] = http("/monitor/status", method="POST")
    answers["HEAD"] = http("/monitor/sessions/" + FIXTURE_SID + "/terminal/" + FIXTURE_TASK + ".txt", method="HEAD")
    answers["range"] = http(
        "/monitor/sessions/" + FIXTURE_SID + "/terminal/" + FIXTURE_TASK + ".txt", headers={"Range": "bytes=0-6"}
    )

    files = {}
    directories = []
    for folder in (root / "store", root / "sessions"):
        for p in sorted(folder.rglob("*")):
            rel = str(p.relative_to(root))
            if p.is_dir():
                directories.append(rel)
                continue
            text = p.read_text()
            if p.name == ".position":
                doc = json.loads(text)
                doc["ino"] = 0
                text = json.dumps(doc)
            elif p.name == ".state.json":
                doc = json.loads(text)
                for record in doc.values():
                    record["ino"] = 0
                text = json.dumps(doc)
            files[rel] = text.replace(str(root), "<fixture>")
    return {"files": files, "directories": directories, "http": answers}


class MonitorContractTest(unittest.TestCase):
    def test_headless_home_matches_original_files_and_http_answers(self):
        from pathlib import Path
        from functools import partial
        from unittest.mock import patch
        from sandboxd.monitor.http import make_handler
        from pcctl import gateway

        self.addCleanup(time.tzset)
        original_strftime = time.strftime

        def strftime(fmt, when=None):
            return original_strftime(fmt, time.localtime(FIXTURE_TIME) if when is None else when)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = fixture_home(root)
            with (
                patch.dict(os.environ, env),
                patch("time.time", return_value=FIXTURE_TIME),
                patch("time.strftime", side_effect=strftime),
                patch(
                    "shutil.disk_usage",
                    return_value=shutil._ntuple_diskusage(100_000_000_000, 20_000_000_000, 80_000_000_000),
                ),
                patch("time.sleep"),
            ):
                time.tzset()
                monitor = Monitor(Config.from_env())
                result = fixture_snapshot(
                    root,
                    monitor,
                    partial(Tail, monitor),
                    partial(Videos, monitor),
                    partial(AgentUsage, monitor),
                    partial(Workers, monitor),
                    partial(Sessions, monitor),
                    make_handler(monitor, gateway.Gateway({"fixture-key-00000000001": "fixture"})),
                )
            time.tzset()
            expected = json.loads((Path(ROOT) / "tests/golden/sandbox_monitor.json").read_text())
            self.assertEqual(result, expected)
            done = json.loads(result["files"][f"sessions/{FIXTURE_SID}/monitor.json"])
            self.assertEqual(done["video"], "none")
            self.assertEqual(done["tasks"], [FIXTURE_TASK])
