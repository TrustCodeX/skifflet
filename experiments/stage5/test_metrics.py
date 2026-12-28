"""Derived views must retain the matching clean and idle baselines."""
import unittest

from metrics import derive
from test_audit import series


class MetricsTests(unittest.TestCase):
    def test_baseline_and_replica_cost(self):
        rows = list(derive(list(series())))
        self.assertEqual(len(rows), 40)
        for row in rows:
            n = row["density"]
            fixed, slope = (20, 1) if row["engine"] == "skifflet" else (40, 3)
            self.assertEqual(row["host_above_clean_kib"], fixed + slope * n)
            self.assertEqual(row["host_increment_per_job_kib"], slope if n else None)
            self.assertEqual(row["median_ready_us"], (n + 1) / 2 if n else None)
            self.assertEqual(row["engine_pss_kib"], 100 if fixed == 20 else 200 + n * 100)

    def test_no_clipping_or_incomplete_guest(self):
        rows = list(series())
        rows[2]["host_used_kib"] = rows[0]["host_used_kib"] - 1
        observed = list(derive(rows))[1]
        self.assertEqual(observed["host_above_clean_kib"], -1)
        self.assertEqual(observed["host_increment_per_job_kib"], -21)
        with self.assertRaises(ValueError):
            list(derive(rows[:-1]))
