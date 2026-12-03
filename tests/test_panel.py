"""Headless tests for the agent panel's data models and daemon polling."""

import unittest
from datetime import datetime
from unittest.mock import Mock, patch

from pcctl import journal, panel
from pcctl.client import DaemonError, DaemonUnavailable


# Selected fields of a running daemon's perf snapshot on this machine.
SNAPSHOT = {
    "cpu": {
        "pct": 4.0,
        "core_max_pct": 25.8,
        "cores": 24,
        "load1": 0.85,
        "freq_mhz": 2749.0,
        "temp_c": 50.1,
        "pct_avg": 4.5,
    },
    "mem": {
        "total_mb": 30971.9,
        "used_mb": 4545.6,
        "avail_mb": 26426.3,
        "pct": 14.7,
        "swap_used_mb": 0,
        "swap_total_mb": 8192.0,
    },
    "gpus": [
        {
            "index": 0,
            "name": "NVIDIA GeForce RTX 4070 SUPER",
            "util_pct": 9,
            "vram_used_mb": 1377.9,
            "vram_total_mb": 12282.0,
            "vram_pct": 11.2,
            "temp_c": 43,
            "power_w": 23.0,
            "fan_pct": 0,
            "util_avg": 9.4,
        }
    ],
}


class AgentTests(unittest.TestCase):
    def test_order_by_state_then_most_recent(self):
        agents = [
            {"key": "idle", "state": "idle", "seen": 100},
            {"key": "unknown", "state": "unknown"},
            {"key": "older", "state": "working", "seen": 17},
            {"key": "waiting", "state": "waiting", "seen": 10},
            {"key": "newer", "state": "working", "seen": 18},
            {"key": "missing", "state": "working", "seen": None},
        ]
        self.assertEqual(
            [agent["key"] for agent in panel.ordered_agents(agents)],
            ["waiting", "newer", "older", "missing", "idle", "unknown"],
        )

    def test_badges_and_time(self):
        for state, text in (("waiting", "ASPETTA TE"), ("working", "AL LAVORO"), ("idle", "FERMO"), ("unknown", "—")):
            with self.subTest(state=state):
                self.assertEqual(panel.agent_state({"state": state}), (state, text))
        self.assertEqual(panel.agent_state({"alive": False, "state": "working"}), ("ended", "TERMINATO"))
        for seconds, age, elapsed in (
            (None, "", ""),
            (0, "da 0 s", "0:00"),
            (42, "da 42 s", "0:42"),
            (199, "da 3 min", "3:19"),
            (3661, "da 1 h", "1:01:01"),
            (90000, "da 1 g", "25:00:00"),
        ):
            with self.subTest(seconds=seconds):
                self.assertEqual(panel.age(seconds), age)
                self.assertEqual(panel.elapsed(seconds), elapsed)
        self.assertEqual(panel.seconds_since(20, 21), 0)

    def test_working_agent_silence(self):
        agent = {"state": "working", "seen": 40}
        self.assertEqual(panel.silence(agent, 340), "")
        self.assertEqual(panel.silence(agent, 400), "nessun segnale da 6 min")
        for values in ({"current": {"op": "shell"}}, {"seen": None}, {"alive": False}, {"state": "idle"}):
            self.assertEqual(panel.silence({**agent, **values}, 400), "")


class NewsTests(unittest.TestCase):
    """Which changes of state become a desktop notification."""

    @staticmethod
    def agent(state, since, key="claude:1", **more):
        return dict({"key": key, "kind": "claude", "pid": 1, "state": state, "state_t": since}, **more)

    def news(self, known, *agents, now):
        return [(what, a["key"]) for what, a in panel.transitions(known, list(agents), now)]

    def test_the_first_look_and_no_change_tell_nothing(self):
        known = {}
        self.assertEqual(self.news(known, self.agent("waiting", 10), now=20), [])
        self.assertEqual(self.news(known, self.agent("waiting", 10), now=30), [])
        self.assertEqual(known, {"claude:1": ("waiting", 10)})

    def test_waiting_then_resumed(self):
        known = {}
        self.news(known, self.agent("working", 0), now=5)
        self.assertEqual(self.news(known, self.agent("waiting", 30), now=31), [("waiting", "claude:1")])
        self.assertEqual(self.news(known, self.agent("working", 40), now=41), [("resumed", "claude:1")])

    def test_only_a_long_turn_is_announced_when_it_ends(self):
        known = {}
        self.news(known, self.agent("working", 0), self.agent("working", 0, key="codex:2"), now=1)
        self.assertEqual(self.news(known, self.agent("idle", 20), self.agent("working", 0, key="codex:2"), now=20), [])
        self.assertEqual(
            self.news(known, self.agent("idle", 20), self.agent("idle", 300, key="codex:2"), now=300),
            [("finished", "codex:2")],
        )

    def test_an_agent_that_exits_is_not_a_finished_turn_but_stops_waiting(self):
        known = {}
        self.news(known, self.agent("working", 0), self.agent("waiting", 0, key="codex:2"), now=1)
        gone = self.agent("working", 0, alive=False)
        self.assertEqual(self.news(known, gone, now=500), [("resumed", "codex:2")])
        self.assertEqual(known, {"claude:1": ("ended", 0)})

    def test_exited_agents_go_last(self):
        agents = [self.agent("waiting", 0, key="a", alive=False, seen=9), self.agent("idle", 0, key="b", seen=1)]
        self.assertEqual([a["key"] for a in panel.ordered_agents(agents)], ["b", "a"])


class ActivityTests(unittest.TestCase):
    def setUp(self):
        self.entry = {
            "t": datetime(2026, 11, 28, 14, 2, 11).timestamp(),
            "op": "shell",
            "agent": "codex",
            "key": "codex:10746",
            "cwd": "/home/me/project",
            "d": {"cmd": "pytest -v\npython script.py", "exit": 1},
            "ms": 123.5,
            "focus": {"app": "Firefox", "title": "Caffè e Straße"},
            "err": "Permission denied",
        }
        self.row = panel.activity_row(self.entry)

    def test_row_reuses_journal_labels_and_keeps_details(self):
        self.assertEqual((self.row.clock, self.row.day), ("14:02:11", "2026-11-28"))
        self.assertEqual(self.row.who, journal.who(self.entry))
        self.assertEqual(self.row.kind, "codex")
        self.assertEqual(self.row.description, journal.describe(self.entry))
        self.assertEqual(self.row.category, journal.category(self.entry))
        self.assertEqual(self.row.focus, "Firefox — Caffè e Straße")
        self.assertEqual(self.row.error, "Permission denied")
        self.assertEqual(self.row.text, "pytest -v\npython script.py")
        self.assertEqual(self.row.cwd, "/home/me/project")
        self.assertEqual(self.row.duration, "123.5 ms")
        self.assertEqual(panel.activity_row({"t": 0, "op": "windows"}).kind, "manual")
        self.assertEqual(panel.activity_row({"t": 0, "op": "click", "agent": "custom"}).kind, "other")

    def test_filters_compose_and_search_all_four_fields(self):
        for search in ("CoDeX:10746", "PyTEST", "FIREFOX", "CAFFÈ", "STRASSE", "DENIED"):
            with self.subTest(search=search):
                self.assertTrue(panel.matches(self.row, chip="errors", agent="codex:10746", search=search))
        self.assertTrue(panel.matches(self.row, chip="shell"))
        for filters in ({"chip": "file"}, {"chip": "desktop"}, {"agent": "claude:16511"}, {"search": "missing"}):
            self.assertFalse(panel.matches(self.row, **filters))
        read = panel.activity_row({**self.entry, "op": "read"})
        self.assertFalse(panel.matches(read))
        self.assertFalse(panel.matches(read, chip="errors"))
        self.assertTrue(panel.matches(read, show_reads=True))
        self.assertTrue(panel.matches(read, chip="errors", show_reads=True))
        click = panel.activity_row({**self.entry, "op": "click", "err": None})
        self.assertTrue(panel.matches(click, chip="desktop"))
        self.assertFalse(panel.matches(click, chip="errors"))

    def test_overlap_on_initial_load(self):
        self.assertEqual(panel.workers.without_overlap([1, 2, 3], [3, 4]), [4])
        self.assertEqual(panel.workers.without_overlap([3, 4], [1, 2, 3, 4, 5]), [5])
        self.assertEqual(panel.workers.without_overlap([1, 2, 3], [4, 5]), [4, 5])
        self.assertEqual(panel.workers.without_overlap([1, 2, 3], [2, 3]), [])
        self.assertEqual(panel.workers.without_overlap([], [1]), [1])

    def test_initial_journal_counts_today_and_appends_entries_once(self):
        midnight = datetime(2026, 11, 29)
        start = midnight.timestamp()
        entries = [{"t": start + n, "op": "edit"} for n in range(403)]
        delayed = {"t": start - 20, "op": "shell"}
        tail = Mock()
        tail.poll.return_value = entries[399:402] + [delayed, entries[402]]
        with patch.object(journal, "collect", side_effect=[entries[:401], entries[2:402]]) as collect:
            loaded, count = panel.workers.load_journal(tail, midnight.date())
        self.assertEqual(loaded, entries[2:402] + [delayed, entries[402]])
        self.assertEqual(count, 403)
        self.assertEqual(collect.call_args.kwargs, {"limit": 400})
        self.assertFalse(collect.call_args_list[0].kwargs["keep"](delayed))


class BufferTests(unittest.TestCase):
    def test_keeps_newest_two_thousand(self):
        buffer = panel.ActivityBuffer()
        self.assertEqual(buffer.push(range(400)), (0, list(range(400))))
        removed, appended = buffer.push(range(400, 2050))
        self.assertEqual(removed, 50)
        self.assertEqual(appended, list(range(400, 2050)))
        self.assertEqual(list(buffer.rows), list(range(50, 2050)))
        self.assertEqual(buffer.push(range(3000, 5100)), (2000, list(range(3100, 5100))))

    def test_pause_preserves_order_and_counts_even_when_rows_expire(self):
        buffer = panel.ActivityBuffer(limit=4)
        buffer.push([1, 2, 3])
        self.assertEqual(buffer.set_paused(True), (0, []))
        self.assertEqual(buffer.push([4]), (0, []))
        self.assertEqual(list(buffer.rows), [1, 2, 3])
        self.assertEqual(buffer.push([5, 6]), (2, []))
        self.assertEqual(list(buffer.rows), [3])
        self.assertEqual(buffer.push([7, 8, 9]), (1, []))
        self.assertEqual(buffer.pending_count, 6)
        self.assertEqual(len(buffer.rows) + len(buffer.pending), 4)
        self.assertEqual(buffer.set_paused(False), (0, [6, 7, 8, 9]))
        self.assertEqual(list(buffer.rows), [6, 7, 8, 9])
        self.assertEqual(buffer.pending_count, 0)
        self.assertEqual(buffer.push([10]), (1, [10]))


class HardwareTests(unittest.TestCase):
    def test_real_snapshot(self):
        expected = [
            panel.Meter("CPU", "4%", 0.04, False),
            panel.Meter("Temp. CPU", "50 °C", 0.501, False),
            panel.Meter("RAM", "4.4/30.2 GB", 0.147, False),
            panel.Meter("GPU", "9%", 0.09, False),
            panel.Meter("VRAM", "1.3/12.0 GB", 0.112, False),
            panel.Meter("Temp. GPU", "43 °C", 0.43, False),
        ]
        meters = panel.hardware_meters(SNAPSHOT)
        self.assertEqual(len(meters), len(expected))
        for actual, wanted in zip(meters, expected):
            self.assertEqual((actual.label, actual.text, actual.warning), (wanted.label, wanted.text, wanted.warning))
            self.assertAlmostEqual(actual.fraction, wanted.fraction)

    def test_missing_metrics_thresholds_and_multiple_gpus(self):
        self.assertEqual(panel.hardware_meters({}), [])
        self.assertEqual(panel.hardware_meters({"cpu": {"pct": 0.0}, "gpus": []}), [panel.Meter("CPU", "0%", 0, False)])
        snapshot = {
            "cpu": {"pct": 85, "temp_c": 80.1},
            "mem": {"used_mb": 900, "total_mb": 1000},
            "gpus": [{"index": 0, "util_pct": 100}, {"index": 2, "temp_c": 80}],
        }
        meters = panel.hardware_meters(snapshot)
        self.assertEqual([meter.label for meter in meters], ["CPU", "Temp. CPU", "RAM", "GPU 0", "Temp. GPU 2"])
        self.assertEqual([meter.warning for meter in meters], [False, True, True, True, False])


class DaemonTests(unittest.TestCase):
    def test_old_daemon_unavailable_then_recovers_with_the_same_client(self):
        stop, emit = Mock(), Mock()
        stop.is_set.side_effect = [False, False, False, True]
        with patch.object(panel.workers, "Client") as make_client:
            client = make_client.return_value
            reply = {"agents": [{"key": "codex:1"}], "now": 123.0}
            client.call.side_effect = [
                DaemonError("unknown method 'agents'"),
                {"snapshot": SNAPSHOT},
                DaemonUnavailable("restarting"),
                reply,
                {"snapshot": SNAPSHOT},
            ]
            panel.workers.daemon_worker(stop, emit)
            make_client.assert_called_once_with("panel", autostart=True, timeout=3.0)
            client.close.assert_called_once_with()
            self.assertEqual(
                [call.args for call in emit.call_args_list],
                [
                    ([], None, SNAPSHOT, "dati degli agenti non disponibili"),
                    ([], None, {}, "demone non raggiungibile"),
                    (reply["agents"], 123.0, SNAPSHOT, "demone connesso"),
                ],
            )
            client.call.assert_any_call("perf", kind="snapshot", text=False)


if __name__ == "__main__":
    unittest.main()
