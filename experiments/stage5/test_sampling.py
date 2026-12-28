"""Synthetic procfs and cgroup fixtures. No VM or real benchmark data."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import sampling as s


class SamplingTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.roles = {key: [] for key in s.ROLES}
        for pid, (role, group) in enumerate([("systemd", "init.scope"), ("journal", "journal"),
                                              ("controller", "engine"), ("runtime", "engine"),
                                              ("workload", "job")], 1):
            self.roles[role].append(pid)
            directory = self.root / str(pid)
            directory.mkdir()
            self.stat(pid, 100)
            (directory / "cgroup").write_text(f"0::/{group}\n")
            (directory / "smaps_rollup").write_text("Pss: 20 kB\nPss_Anon: 19 kB\n")
            (self.root / group).mkdir(exist_ok=True)
            (self.root / group / "memory.current").write_text("4096\n")
        (self.root / "meminfo").write_text("MemTotal: 400 kB\nMemAvailable: 300 kB\n")

    def stat(self, pid, start):
        (self.root / str(pid) / "stat").write_text(f"{pid} (a ) b) S " + "0 " * 18 + str(start))

    def collect(self, change=lambda: None, ns=s.WINDOW_NS):
        (self.root / "stat").write_text("cpu 1 2 3 4 5 6 7 8 9 10\n")

        def advance(seconds):
            self.assertEqual(seconds, 60)
            (self.root / "stat").write_text("cpu 11 2 3 84 10 6 7 13 19 10\n")
            change()

        with patch.object(s.time, "sleep", advance), patch.object(s.time, "monotonic_ns", side_effect=[0, ns]):
            return s.sample(lambda: self.roles, proc=self.root, cgroup=self.root)

    def test_separate_views_and_shared_charge(self):
        gauges, overhead = self.collect()
        self.assertEqual(set(gauges), set(s.GAUGES) | {"elapsed_us"})
        self.assertEqual(gauges["elapsed_us"], 60_000_000)
        self.assertEqual(gauges["cpu_busy_ppm"], 100_000)
        self.assertEqual(gauges["host_used_kib"], 100)
        self.assertEqual(gauges["engine_cgroup_kib"], 4)
        self.assertEqual(gauges["workload_cgroup_kib"], 4)
        self.assertEqual(gauges["workload_pss_kib"], 20)
        self.assertGreaterEqual(overhead["observer_cpu_us"], 0)

    def test_regression_and_interruption(self):
        with self.assertRaises(ValueError):
            s.cpu_usage((1,) * 8, (2, 2, 2, 2, 0, 2, 2, 2))
        with self.assertRaisesRegex(ValueError, "short CPU"):
            self.collect(ns=s.WINDOW_NS - 1)

    def test_changed_identity_and_movement(self):
        with self.assertRaisesRegex(ValueError, "process or cgroup"):
            self.collect(lambda: self.stat(5, 101))
        with self.assertRaisesRegex(ValueError, "process or cgroup"):
            self.collect(lambda: (self.root / "5/cgroup").write_text("0::/other\n"))

    def test_invalid_inventory(self):
        self.roles["shim"].append(5)
        with self.assertRaisesRegex(ValueError, "repeated PID"):
            self.collect()

    def test_overlapping_charges(self):
        for path in ("engine", "engine/child", "../outside", ""):
            with self.subTest(path=path), self.assertRaises(ValueError):
                (self.root / "5/cgroup").write_text("0::/" + path + "\n")
                self.collect()

    def test_missing_or_unusable_pss(self):
        for bad in ("Pss_Anon: 1 kB", "Pss: 0 kB", "Pss: 3 B", "Pss: 1 kB\nPss: 1 kB"):
            with self.subTest(text=bad), self.assertRaises(ValueError):
                (self.root / "5/smaps_rollup").write_text(bad)
                self.collect()
