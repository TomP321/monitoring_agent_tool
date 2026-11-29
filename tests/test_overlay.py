"""The "agent at work" band: who counts as an agent, and when the band is on (no desktop needed)."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pcctl import agent, overlay  # noqa: E402


class FakeBus:
    def __init__(self):
        self.calls, self.fail = [], False

    def call_sync(self, _name, _path, _iface, method, args, *_rest):
        if self.fail:
            from gi.repository import GLib
            raise GLib.Error("gone")
        import json
        self.calls.append((method, json.loads(args.unpack()[0])))


class FakeShell:
    def __init__(self, version=3):
        self.bus, self.version = FakeBus(), version

    def state(self, max_age=0.0):
        return None if self.version is None else {"version": self.version, "overlay": {}}


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class OverlayTest(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self._monotonic = overlay.time.monotonic
        overlay.time.monotonic = self.clock
        self.shell = FakeShell()
        self.logs = []
        self.ov = overlay.Overlay({"overlay": True, "overlay_hold_s": 45, "overlay_colors": {"codex": "#101010",
                                                                                         "other": "nonsense"}},
                                  self.shell, self.logs.append)
        self.claude = {"kind": "claude", "key": "claude:10"}
        self.codex = {"kind": "codex", "key": "codex:20"}

    def tearDown(self):
        overlay.time.monotonic = self._monotonic

    def last(self):
        return self.shell.bus.calls[-1][1]

    def test_use_shows_the_agents_colour(self):
        self.ov.note("screenshot", self.claude, {})
        self.assertEqual(self.last()["visible"], True)
        self.assertEqual(self.last()["color"], "#D97757")
        self.assertNotIn("capture_visible", self.last())
        self.assertEqual(self.ov.shown, "claude")

    def test_configured_colour_and_bad_colour(self):
        self.ov.note("actions", self.codex, {})
        self.assertEqual(self.last()["color"], "#101010")
        self.clock.t += 1
        self.ov.note("actions", {"kind": "gemini", "key": "x:1"}, {})
        self.assertEqual(self.last()["color"], overlay.COLORS["other"])     # invalid override ignored

    def test_reading_state_is_not_use(self):
        for method, params in (("perf", {}), ("status", {}), ("windows", {}), ("windows", {"action": "list"}),
                               ("monitors", {})):
            self.ov.note(method, self.claude, params)
        self.assertEqual(self.shell.bus.calls, [])
        self.ov.note("windows", self.claude, {"action": "focus"})
        self.assertTrue(self.last()["visible"])

    def test_silence_takes_it_down_and_hooks_keep_it_alive(self):
        self.ov.note("actions", self.claude, {})
        self.clock.t += 40
        self.ov.note("perf", dict(self.claude, event="alive"), {})      # PostToolUse of some other tool
        self.clock.t += 40
        self.ov.tick()
        self.assertEqual(self.ov.shown, "claude")
        self.clock.t += 46
        self.ov.tick()
        self.assertIsNone(self.ov.shown)
        self.assertEqual(self.last(), {"visible": False})

    def test_end_of_turn(self):
        self.ov.note("actions", self.claude, {})
        self.ov.note("ping", dict(self.claude, event="end"), {})
        self.assertEqual(self.last(), {"visible": False})
        n = len(self.shell.bus.calls)
        self.ov.note("perf", dict(self.claude, event="alive"), {})      # later hooks do not bring it back
        self.ov.note("perf", dict(self.claude, event="end"), {})
        self.ov.tick()
        self.assertEqual(len(self.shell.bus.calls), n)

    def test_two_agents_most_recent_wins(self):
        self.ov.note("actions", self.claude, {})
        self.clock.t += 1
        self.ov.note("screenshot", self.codex, {})
        self.assertEqual(self.ov.shown, "codex")
        self.ov.note("ping", dict(self.codex, event="end"), {})
        self.assertEqual(self.ov.shown, "claude")
        self.assertEqual(self.last()["color"], "#D97757")

    def test_refresh_keeps_the_shell_side_alive(self):
        self.ov.note("actions", self.claude, {})
        n = len(self.shell.bus.calls)
        self.clock.t += 1
        self.ov.tick()
        self.assertEqual(len(self.shell.bus.calls), n)                  # too soon
        self.clock.t += 1.5
        self.ov.tick()
        self.assertEqual(len(self.shell.bus.calls), n + 1)
        self.assertGreater(self.last()["ttl_ms"], overlay.REFRESH_S * 2000)

    def test_old_extension_is_tolerated(self):
        self.shell.version = 1
        self.ov.note("actions", self.claude, {})
        self.ov.tick()
        self.assertEqual(self.shell.bus.calls, [])
        self.assertEqual(len(self.logs), 1)
        self.assertFalse(self.ov.status()["supported"])
        self.shell.version = 3                                          # after the next login
        self.clock.t += 11
        self.ov.note("actions", self.claude, {})
        self.assertTrue(self.last()["visible"])

    def test_leaky_extension_keeps_the_band_in_captures(self):
        self.shell.version = overlay.LEAKY_EXTENSION
        self.ov.note("actions", self.claude, {})
        self.assertIs(self.last().get("capture_visible"), True)

    def test_shell_errors_never_propagate(self):
        self.shell.bus.fail = True
        self.ov.note("actions", self.claude, {})
        self.ov.tick()
        self.assertIsNone(self.ov.shown)

    def test_disabled_and_garbage(self):
        off = overlay.Overlay({"overlay": False}, self.shell, self.logs.append)
        off.note("actions", self.claude, {})
        for junk in (None, "claude", {}, {"kind": "claude"}, {"key": 5}, {"key": "manual", "kind": "claude"}):
            self.ov.note("actions", junk, {})
        self.assertEqual(self.shell.bus.calls, [])

    def test_recording_keeps_the_band_on_past_the_end_of_the_turn(self):
        self.ov.note("record", self.codex, {"action": "start"})
        self.ov.pin("record:r1", "codex", 600)
        self.assertEqual(self.last()["color"], "#101010")
        self.ov.note("ping", dict(self.codex, event="end"), {})      # the agent's turn is over...
        self.clock.t += 300                                           # ...and it has been silent for minutes
        self.ov.tick()
        self.assertTrue(self.last()["visible"])
        self.ov.unpin("record:r1")                                    # the recording stopped
        self.assertFalse(self.last()["visible"])
        self.ov.unpin("record:r1")                                    # twice is harmless

    def test_a_forgotten_pin_expires(self):
        self.ov.pin("record:r1", "nobody-knows", 60)
        self.assertEqual(self.last()["color"], overlay.COLORS["other"])
        self.clock.t += 61
        self.ov.tick()
        self.assertFalse(self.last()["visible"])

    def test_record_status_is_not_use(self):
        self.ov.note("record", self.claude, {"action": "status"})
        self.ov.note("record", self.claude, {"action": "frames"})
        self.assertEqual(self.shell.bus.calls, [])

    # ---------------------------------------------------------------- one monitor, not all of them
    def per_monitor(self, version=4, default=1):
        from types import SimpleNamespace as M
        self.shell.version = version
        self.ov.layout = lambda: [M(index=0, x=0, y=0), M(index=1, x=2560, y=0)]
        self.ov.default = lambda: default

    def test_only_the_monitor_in_use_is_framed(self):
        self.per_monitor()
        self.ov.note("screenshot", self.claude, {}, {1})
        self.assertEqual(self.last()["monitors"], [[2560, 0, "#D97757"]])
        self.assertEqual((self.ov.shown, self.ov.shown_areas), ("claude", {1: "claude"}))

    def test_what_is_not_tied_to_a_monitor_counts_for_the_last_one_or_the_default(self):
        self.per_monitor()
        self.ov.note("clipboard_set", self.claude, {"text": "x"})            # nothing used yet: the default
        self.assertEqual(self.last()["monitors"], [[2560, 0, "#D97757"]])
        self.clock.t += 1
        self.ov.note("screenshot", self.claude, {}, {0})
        self.clock.t += 1
        self.ov.note("actions", self.claude, {"steps": [{"op": "key", "keys": "a"}]})   # the keyboard: where it was
        self.assertEqual([m[:2] for m in self.last()["monitors"]], [[0, 0], [2560, 0]])
        self.assertEqual(self.ov.status()["agents"][0]["monitors"], [0, 1])

    def test_a_monitor_left_behind_loses_the_band_but_the_last_one_keeps_it(self):
        self.per_monitor()
        self.ov.note("screenshot", self.claude, {}, {0})
        self.clock.t += 10
        self.ov.note("screenshot", self.claude, {}, {1})
        self.assertEqual(len(self.last()["monitors"]), 2)
        for _ in range(5):                         # it keeps working on monitor 1 only
            self.clock.t += 10
            self.ov.note("actions", self.claude, {"steps": []}, {1})
        self.assertEqual(self.last()["monitors"], [[2560, 0, "#D97757"]])
        for _ in range(8):                         # ...then only its hooks say it is alive: monitor 1 stays
            self.clock.t += 10
            self.ov.note("hook", dict(self.claude, event="alive"), {})
            self.ov.tick()
        self.assertEqual(self.last()["monitors"], [[2560, 0, "#D97757"]])

    def test_two_agents_two_monitors_two_colours(self):
        self.per_monitor()
        self.ov.note("screenshot", self.claude, {}, {1})
        self.clock.t += 1
        self.ov.note("screenshot", self.codex, {}, {0})
        self.assertEqual(self.last()["monitors"], [[0, 0, "#101010"], [2560, 0, "#D97757"]])
        self.clock.t += 1
        self.ov.note("actions", self.codex, {"steps": []}, {1})          # the same monitor: the latest user's colour
        self.assertEqual(self.last()["monitors"], [[0, 0, "#101010"], [2560, 0, "#101010"]])
        self.ov.note("hook", dict(self.codex, event="end"), {})
        self.assertEqual(self.last()["monitors"], [[2560, 0, "#D97757"]])

    def test_an_extension_that_cannot_choose_frames_every_monitor(self):
        self.per_monitor(version=3)
        self.ov.note("screenshot", self.claude, {}, {1})
        self.assertNotIn("monitors", self.last())
        self.assertFalse(self.ov.status()["per_monitor"])

    def test_recording_and_preview_on_a_monitor(self):
        self.per_monitor()
        self.ov.pin("record:r1", "codex", 30, [0])
        self.assertEqual(self.last()["monitors"], [[0, 0, "#101010"]])
        self.ov.unpin("record:r1")
        self.ov.manual("claude", 5)                                       # a preview: every monitor
        self.assertNotIn("monitors", self.last())
        self.ov.manual("claude", 5, [1])
        self.assertEqual(self.last()["monitors"], [[2560, 0, "#D97757"]])

    def test_manual_preview(self):
        self.ov.manual("codex", 3)
        self.assertEqual(self.last()["color"], "#101010")
        self.clock.t += 3.5
        self.ov.tick()
        self.assertEqual(self.last(), {"visible": False})


class AgentTest(unittest.TestCase):
    def test_classify(self):
        c = agent._classify
        self.assertEqual(c("claude", ["claude"]), "claude")
        self.assertEqual(c("claude", ["/home/u/.local/bin/claude", "--chrome-native-host"]), "claude")
        self.assertEqual(c("codex", ["/home/u/.codex/bin/codex", "app-server"]), "codex")
        self.assertEqual(c("node", ["node", "/usr/lib/node_modules/@anthropic-ai/claude-code/cli.js"]), "claude")
        self.assertEqual(c("node", ["node", "--no-warnings", "/opt/codex/bin/codex.js"]), "codex")
        # not agents: helpers, and shells whose command line merely mentions an agent's directory
        self.assertIsNone(c("codex-code-mode", ["/x/codex-code-mode-host"]))
        self.assertIsNone(c("bash", ["/bin/bash", "-c", "source /home/u/.claude/shell-snapshots/s.sh && ls"]))
        self.assertIsNone(c("python3", ["/usr/bin/python3", "/home/u/.local/share/pcctl/bin/pcctl", "hook", "stop"]))
        self.assertIsNone(c("node", ["node", "server.js"]))

    def test_detect_walks_up_to_the_nearest_agent(self):
        tree = {50: (40, "python3", ["python3", "pcctl"]), 40: (30, "bash", ["bash", "-c", "x"]),
                30: (20, "codex", ["codex", "exec"]), 20: (10, "bash", ["bash"]), 10: (1, "claude", ["claude"])}
        real_proc, real_ppid = agent._proc, agent.os.getppid
        agent._proc, agent.os.getppid = tree.get, lambda: 50
        try:
            self.assertEqual(agent.detect(), {"kind": "codex", "key": "codex:30"})
            tree[30] = (20, "sh", ["sh"])
            self.assertEqual(agent.detect(), {"kind": "claude", "key": "claude:10"})
            tree[10] = (1, "gnome-terminal-", ["gnome-terminal-server"])
            self.assertIsNone(agent.detect())
            self.assertEqual(agent.detect(hint="codex-mcp-client"), {"kind": "codex", "key": "codex:50"})
            self.assertEqual(agent.detect(hint="gemini-cli", fallback="other"), {"kind": "other", "key": "other:50"})
        finally:
            agent._proc, agent.os.getppid = real_proc, real_ppid

    def test_detect_here(self):
        # The test suite itself may or may not run under an agent; the answer must be well-formed either way.
        who = agent.detect()
        self.assertTrue(who is None or (who["kind"] in agent.KINDS and who["key"].startswith(who["kind"] + ":")))


if __name__ == "__main__":
    unittest.main()
