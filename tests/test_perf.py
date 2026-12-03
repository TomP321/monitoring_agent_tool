import subprocess
import threading
import os
import time
import unittest
from unittest.mock import patch

from pcctl import perf
from pcctl.perf import gpu as gpu_module
from pcctl.perf import linux, reader


class FakeSensors:
    def __init__(self):
        self.now = 0.0
        self.cpu = 10
        self.ram = 4000
        self.swap = 0
        self.cpu_temp = 50
        self.gpu_util = 15
        self.vram = 256
        self.gpu_temp = 42
        self.nvme_temp = 40
        self.has_gpu = True
        self.leader = {"pid": 4, "name": "python3 train.py", "vram_mb": 2048}
        self.vram_leaders = {0: self.leader}

    def clock(self):
        return self.now

    def __call__(self):
        process = {"pid": 4, "name": "python3 train.py", "cpu_pct": 60, "rss_mb": 4096}
        other = {"pid": 7, "name": "firefox", "cpu_pct": 10, "rss_mb": 1024}
        cpu = {
            "pct": self.cpu,
            "core_max_pct": 70,
            "cores": 24,
            "load1": 1.2,
            "freq_mhz": 3600,
            "temp_c": self.cpu_temp,
        }
        mem = {
            "total_mb": 10000,
            "used_mb": self.ram,
            "avail_mb": 10000 - self.ram,
            "pct": self.ram / 100,
            "swap_used_mb": self.swap,
            "swap_total_mb": 2048,
        }
        gpu = {
            "index": 0,
            "name": "NVIDIA GeForce RTX 4070 SUPER",
            "util_pct": self.gpu_util,
            "vram_used_mb": self.vram,
            "vram_total_mb": 4096,
            "vram_pct": self.vram / 40.96,
            "temp_c": self.gpu_temp,
            "power_w": 6,
            "fan_pct": 0,
        }
        temps = {"cpu": self.cpu_temp, "nvme0": self.nvme_temp}
        if self.has_gpu:
            temps["gpu0"] = self.gpu_temp
        return {
            "ts": 1_700_000_000.0 + self.now,
            "cpu": cpu,
            "mem": mem,
            "gpus": [gpu] if self.has_gpu else [],
            "temps": temps,
            "top_cpu": [process, other],
            "top_mem": [process, other],
            "top_vram": [dict(self.leader)] if self.has_gpu else [],
        }


class SamplerTests(unittest.TestCase):
    def test_real_snapshot_shape_and_sample_cost(self):
        sampler = perf.PerfSampler()
        before = time.perf_counter()
        snap = sampler.sample_now()
        cost = time.perf_counter() - before
        budget = 2.0 if os.environ.get("CI") else 0.050  # a shared CI machine is not a workstation
        self.assertLess(cost, budget, f"sample took {cost * 1000:.1f} ms with the process scan")
        self.assertEqual(set(snap), {"ts", "cpu", "mem", "gpus", "temps", "top_cpu", "top_mem", "top_vram"})
        self.assertIsInstance(snap["ts"], float)
        self.assertEqual(set(snap["cpu"]), {"pct", "pct_avg", "core_max_pct", "cores", "load1", "freq_mhz", "temp_c"})
        self.assertGreater(snap["cpu"]["cores"], 0)
        self.assertEqual(set(snap["mem"]), {"total_mb", "used_mb", "avail_mb", "pct", "swap_used_mb", "swap_total_mb"})
        self.assertAlmostEqual(snap["mem"]["used_mb"], snap["mem"]["total_mb"] - snap["mem"]["avail_mb"], delta=0.2)
        for gpu in snap["gpus"]:
            self.assertEqual(
                set(gpu),
                {
                    "index",
                    "name",
                    "util_pct",
                    "util_avg",
                    "vram_used_mb",
                    "vram_total_mb",
                    "vram_pct",
                    "temp_c",
                    "power_w",
                    "fan_pct",
                },
            )
            self.assertEqual(snap["temps"][f"gpu{gpu['index']}"], gpu["temp_c"])
        for key, field in (("top_cpu", "cpu_pct"), ("top_mem", "rss_mb"), ("top_vram", "vram_mb")):
            rows = snap[key]
            self.assertLessEqual(len(rows), 5)
            self.assertEqual([row[field] for row in rows], sorted((row[field] for row in rows), reverse=True))
            for row in rows:
                self.assertIsInstance(row["pid"], int)
                self.assertTrue(0 < len(row["name"]) <= 40)

    def test_process_scan_is_throttled(self):
        sampler = perf.PerfSampler()
        with patch.object(sampler.reader, "scan_processes", wraps=sampler.reader.scan_processes) as scan:
            sampler.sample_now()
            sampler.sample_now()
        scan.assert_called_once()

    def test_background_thread_starts_once_and_restarts(self):
        sensors = FakeSensors()
        sampled = threading.Event()

        def reader():
            sampled.set()
            return sensors()

        sampler = perf.PerfSampler(interval=0.01, reader=reader)
        self.addCleanup(sampler.stop)
        sampler.start()
        worker = sampler.thread
        self.assertTrue(worker.daemon)
        self.assertTrue(sampled.wait(1))
        sampler.start()
        self.assertIs(worker, sampler.thread)
        self.assertEqual(sampler.snapshot(top=1)["cpu"]["pct"], 10)
        sampler.stop()
        sampler.stop()
        self.assertFalse(worker.is_alive())
        sampled.clear()
        sampler.start()
        self.assertTrue(sampled.wait(1))
        self.assertIsNot(worker, sampler.thread)

    def test_missing_readings_and_nvidia_smi_fallback(self):
        with (
            patch.object(reader, "NVML", side_effect=OSError),
            patch.object(linux, "read", return_value=b""),
            patch.object(linux, "frequency_paths", return_value=[]),
            patch.object(linux, "temperature_paths", return_value={}),
            patch.object(gpu_module.shutil, "which", return_value=None),
        ):
            snap = perf.PerfSampler().snapshot()
        self.assertEqual(snap["gpus"], [])
        self.assertEqual(snap["top_vram"], [])
        self.assertIsNone(snap["cpu"]["pct"])
        self.assertIsNone(snap["cpu"]["freq_mhz"])
        self.assertIsNone(snap["cpu"]["temp_c"])
        self.assertIsNone(snap["temps"]["cpu"])
        self.assertIsNone(snap["mem"]["used_mb"])

        output = '0, "NVIDIA test card", 12, 512, 4096, 41, 5.96, [Not Supported]\n'
        completed = subprocess.CompletedProcess([], 0, stdout=output, stderr="")
        with (
            patch.object(reader, "NVML", side_effect=OSError),
            patch.object(gpu_module.shutil, "which", return_value="/usr/bin/nvidia-smi"),
            patch.object(gpu_module.subprocess, "run", return_value=completed) as run,
        ):
            snap = perf.PerfSampler().snapshot()
        self.assertIn("--format=csv,noheader,nounits", run.call_args.args[0])
        (gpu,) = snap["gpus"]
        self.assertEqual(
            (gpu["index"], gpu["name"], gpu["util_pct"], gpu["vram_pct"]), (0, "NVIDIA test card", 12, 12.5)
        )
        self.assertEqual(gpu["power_w"], 6)
        self.assertIsNone(gpu["fan_pct"])
        self.assertEqual(snap["top_vram"], [])

    def test_interpreter_names(self):
        examples = [
            (b"python3", b"/usr/bin/python3\0-u\0/home/user/train.py\0", "python3 train.py"),
            (b"python3.14", b"python3.14\0-X\0dev\0-m\0pcctl.perf\0", "python3.14 pcctl.perf"),
            (b"node", b"node\0--require\0/setup.js\0/work/server.js\0", "node server.js"),
            (b"java", b"java\0-cp\0lib\0-jar\0/app/service.jar\0", "java service.jar"),
            (b"python3", b"python3\0-c\0private inline source\0", "python3"),
        ]
        for comm, cmdline, expected in examples:
            with self.subTest(expected=expected), patch.object(linux, "read", return_value=cmdline):
                self.assertEqual(linux.process_name(1, comm), expected)


class ChangeTests(unittest.TestCase):
    def setUp(self):
        self.sensors = FakeSensors()
        self.sampler = self.make_sampler()

    def make_sampler(self, **options):
        return perf.PerfSampler(reader=self.sensors, clock=self.sensors.clock, **options)

    def sample(self, seconds=11, **readings):
        self.sensors.now += seconds
        for key, value in readings.items():
            setattr(self.sensors, key, value)
        return self.sampler.sample_now()

    def test_client_baselines_delta_and_process_details(self):
        self.assertIsNone(self.sampler.changes("claude"))
        self.sample(cpu=35, ram=6048, vram=1280, swap=1024, gpu_util=65)
        self.assertIsNone(self.sampler.changes("codex"))
        report = self.sampler.changes("claude")
        self.assertEqual(report["since_s"], 11)
        self.assertEqual(set(report), {"since_s", "items", "snapshot"})
        items = {item["metric"]: item for item in report["items"]}
        self.assertEqual(set(items), {"cpu_pct", "mem_used_mb", "gpu0_vram_used_mb", "swap_used_mb", "gpu0_util_pct"})
        self.assertEqual(
            items["cpu_pct"],
            {
                "metric": "cpu_pct",
                "from": 10,
                "to": 35,
                "unit": "%",
                "kind": "delta",
                "detail": "top: python3 train.py 60%",
            },
        )
        self.assertEqual(items["mem_used_mb"]["detail"], "top: python3 train.py 4 GB")
        self.assertEqual(items["gpu0_vram_used_mb"]["detail"], "top: python3 train.py 2 GB")
        self.assertIsNone(self.sampler.changes("claude"))
        self.assertIsNone(self.sampler.changes("codex"))

    def test_ram_crossing_hysteresis_survives_a_forced_baseline_in_band(self):
        self.sensors.ram = 8400
        self.assertIsNone(self.sampler.changes("client"))
        self.sample(ram=8500)
        (up,) = self.sampler.changes("client")["items"]
        self.assertEqual((up["metric"], up["kind"], up["from"], up["to"]), ("mem_pct", "crossed_up", 84, 85))
        self.sample(ram=8300)
        self.assertIsNone(self.sampler.changes("client"))
        self.assertEqual(self.sampler.changes("client", force=True)["items"], [])
        self.sample(ram=8490)
        self.assertIsNone(self.sampler.changes("client"))
        self.sample(ram=8200)
        (down,) = self.sampler.changes("client")["items"]
        self.assertEqual((down["metric"], down["kind"], down["from"], down["to"]), ("mem_pct", "crossed_down", 83, 82))
        self.assertEqual([event["items"][0]["kind"] for event in self.sampler.events()], ["crossed_up", "crossed_down"])

    def test_other_crossings_and_temperature_delta(self):
        self.sensors.ram = 9300
        self.sensors.cpu = 89
        self.sensors.cpu_temp = 79
        self.sensors.gpu_temp = 70
        self.sensors.vram = 3680
        self.sensors.nvme_temp = 69
        self.sampler.changes("client")
        self.sample(cpu=90, cpu_temp=91, gpu_temp=55, vram=3690, nvme_temp=70, ram=9500)
        report = self.sampler.changes("client")
        self.assertCountEqual(
            [(item["metric"], item["kind"]) for item in report["items"]],
            [
                ("cpu_pct", "crossed_up"),
                ("cpu_temp_c", "crossed_up"),
                ("cpu_temp_c", "crossed_up"),
                ("gpu0_temp_c", "delta"),
                ("gpu0_vram_pct", "crossed_up"),
                ("nvme0_temp_c", "crossed_up"),
                ("mem_pct", "crossed_up"),
            ],
        )

    def test_smoothing_ignores_a_single_spike(self):
        for _ in range(5):
            self.sample(seconds=2)
        self.assertIsNone(self.sampler.changes("client"))
        spike = self.sample(seconds=2, cpu=100, gpu_util=100, cpu_temp=80)
        self.assertEqual(spike["cpu"]["pct"], 100)
        self.assertEqual(spike["cpu"]["pct_avg"], 28)
        self.assertEqual(spike["gpus"][0]["util_avg"], 32)
        self.assertIsNone(self.sampler.changes("client"))
        self.assertEqual(self.sampler.events(), [])

        for _ in range(5):
            self.sample(seconds=2, cpu=10, gpu_util=15, cpu_temp=50)
            self.assertIsNone(self.sampler.changes("client"))
        self.sample(seconds=2, cpu=100, gpu_util=100)
        for _ in range(4):
            self.sample(seconds=2)
        report = self.sampler.changes("client")
        self.assertTrue(any(item["metric"] == "cpu_pct" for item in report["items"]))

    def test_force_and_peek(self):
        first = self.sampler.changes("client", force=True)
        self.assertEqual((first["since_s"], first["items"]), (0, []))
        self.sample(ram=6500)
        peek = self.sampler.changes("client", peek=True)
        self.assertEqual(self.sampler.changes("client", peek=True, force=True), peek)
        self.assertEqual(self.sampler.changes("client"), peek)
        self.assertIsNone(self.sampler.changes("client"))

        self.sample(ram=7400)
        self.assertEqual(self.sampler.changes("client", force=True)["items"], [])
        self.sample(ram=5100)
        (item,) = self.sampler.changes("client")["items"]
        self.assertEqual((item["from"], item["to"]), (7400, 5100))

    def test_threshold_overrides_and_lru(self):
        self.sampler = self.make_sampler(thresholds={"cpu_delta_pct": 5})
        for index in range(200):
            self.assertIsNone(self.sampler.changes(str(index)))
        self.assertIsNone(self.sampler.changes("0"))
        self.assertIsNone(self.sampler.changes("new"))
        self.sample(cpu=15)
        self.assertEqual(self.sampler.changes("0")["items"][0]["to"], 15)
        self.assertIsNotNone(self.sampler.changes("new"))
        self.assertIsNone(self.sampler.changes("1"))
        self.assertEqual(perf.DEFAULT_THRESHOLDS["cpu_delta_pct"], 25)

    def test_sensor_can_appear_after_baseline_creation(self):
        self.sensors.cpu_temp = None
        self.sampler.changes("client")
        self.sample(cpu_temp=70)
        self.assertIsNone(self.sampler.changes("client"))
        self.sample(cpu_temp=82)
        (item,) = self.sampler.changes("client")["items"]
        self.assertEqual((item["from"], item["to"], item["kind"]), (70, 82, "crossed_up"))

    def test_snapshot_top_limit_and_returned_data_isolated(self):
        snap = self.sampler.snapshot(top=1)
        self.assertEqual(len(snap["top_cpu"]), 1)
        snap["top_cpu"][0]["name"] = "changed"
        snap["cpu"]["pct"] = 0
        self.assertEqual(self.sampler.snapshot()["top_cpu"][0]["name"], "python3 train.py")
        self.assertEqual(self.sampler.snapshot(top=0)["top_mem"], [])
        self.assertEqual(self.sampler.snapshot()["cpu"]["pct"], 10)

    def test_downsampled_history_window_and_missing_gpu(self):
        self.sampler = self.make_sampler(history_seconds=8)
        self.assertEqual(self.sampler.history()["ts"], [])
        for index in range(9):
            self.sample(seconds=2, cpu=index, has_gpu=index < 6)
        history = self.sampler.history(points=3)
        self.assertEqual(
            set(history),
            {"interval_s", "ts", "cpu_pct", "mem_used_mb", "gpu_util_pct", "vram_used_mb", "cpu_temp_c", "gpu_temp_c"},
        )
        self.assertEqual(history["interval_s"], 4.0)
        self.assertEqual(history["cpu_pct"], [4, 6, 8])
        self.assertEqual(history["ts"], [1_700_000_010.0, 1_700_000_014.0, 1_700_000_018.0])
        self.assertEqual(history["gpu_util_pct"], [15, None, None])
        self.assertEqual(history["vram_used_mb"], [256, None, None])
        self.assertEqual(self.sampler.history(seconds=3)["cpu_pct"], [7, 8])
        self.assertEqual(self.sampler.history(points=1)["cpu_pct"], [8])
        self.assertEqual(self.sampler.history(points=0)["ts"], [])

    def test_global_delta_uses_a_sixty_second_reference_and_fires_once(self):
        self.sampler = self.make_sampler(history_seconds=12)
        self.sampler.sample_now()
        for _ in range(4):
            self.sample(seconds=10)
        self.sample(seconds=10, cpu=55)
        self.assertEqual(self.sampler.events(), [])
        self.sample(seconds=10)
        (event,) = self.sampler.events()
        self.assertEqual(event["id"], 1)
        (delta,) = event["items"]
        self.assertEqual((delta["metric"], delta["from"], delta["to"], delta["kind"]), ("cpu_pct", 10, 55, "delta"))
        self.assertEqual(len(event["text"].splitlines()), 1)
        self.sample(seconds=2)
        self.assertEqual(self.sampler.events(since_id=1), [])
        self.assertEqual(self.sampler.changes("new", force=True)["items"], [])

    def test_event_ring_and_since_id(self):
        self.sampler.sample_now()
        for index in range(205):
            self.sample(nvme_temp=65 if index % 2 else 75)
        events = self.sampler.events(limit=300)
        self.assertEqual([event["id"] for event in events], list(range(6, 206)))
        self.assertEqual([event["id"] for event in self.sampler.events(since_id=200, limit=2)], [201, 202])
        events[0]["items"].clear()
        self.assertEqual(len(self.sampler.events(limit=1)[0]["items"]), 1)

    def test_formatters(self):
        snap = self.sampler.snapshot()
        text = perf.format_snapshot(snap, top=1)
        self.assertLessEqual(len(text.splitlines()), 6)
        for part in ("CPU 10%", "RAM", "GPU RTX 4070 SUPER 15%", "fan 0%", "python3 train.py"):
            self.assertIn(part, text)
        self.assertNotIn("firefox", text)
        uninitialized = self.sampler.changes("client", force=True)
        self.assertTrue(perf.format_changes(uninitialized).startswith("PERF CHANGE: CPU"))
        self.sample(cpu=60, ram=6500, vram=1500, swap=1200, gpu_util=65)
        changes = perf.format_changes(self.sampler.changes("client"))
        self.assertTrue(changes.startswith("PERF CHANGE:"))
        self.assertIn("CPU 10% → 60%", changes)
        self.assertIn("top: python3 train.py", changes)
        self.assertEqual(len(changes.splitlines()), 4)
        self.assertIn("+1 more", changes)


if __name__ == "__main__":
    unittest.main()
