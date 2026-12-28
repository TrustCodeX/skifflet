"""Synthetic records for the offline analyzer. These are never benchmark data."""
import unittest
import analysis as a


def example():
    for key in a.plan():
        n = key["density"]
        active = int(key["phase"] != "clean")
        fixed, slope = (20, 1) if key["engine"] == "skifflet" else (40, 3)
        row = dict.fromkeys(a.GAUGES, 0)
        for role, count in (("controller", active), ("systemd", 1), ("journal", 1), ("workload", n)):
            row[role + "_count"] = count
            row[role + "_pss_kib"] = count * 100
        yield dict(row, **key, verified=True, elapsed_us=60_001_000,
                   host_used_kib=1000 * key["round"] + active * fixed + n * slope,
                   recovery_us=1 if active else None,
                   ready_us=list(range(1, n + 1)), release_us=[1] * n)


class PlanTests(unittest.TestCase):
    def test_balanced_pairs(self):
        rows = list(a.plan())
        self.assertEqual(len(rows), 50)
        self.assertEqual([r["engine"] for r in rows[::5]], ["skifflet", "docker", "docker", "skifflet"] * 2
                         + ["skifflet", "docker"])
        self.assertEqual(sum(r["window_s"] for r in rows), 3000)
        with self.assertRaises(ValueError):
            list(a.plan(4))

    def test_paired_deltas_and_equal_weight(self):
        rows = {r[:5]: r[5:] for r in a.report(example())}
        diff = "skifflet_minus_docker"
        self.assertEqual(rows["idle", 0, "fixed", "host_used_kib", diff], (5, -20, -20, -20))
        for n in (1, 10, 100):
            self.assertEqual(rows["loaded", n, "per_workload", "host_used_kib", diff], (5, -2, -2, -2))
        self.assertEqual(rows["loaded", 100, "within_run_median", "ready_us", "docker"],
                         (5, 50.5, 50.5, 50.5))

    def test_pair_before_aggregation(self):
        rows = list(example())
        for row in rows:
            if row["phase"] == "idle":
                times = [1, 1, 10, 11, 12] if row["engine"] == "skifflet" else [1, 7, 8, 9, 22]
                row["recovery_us"] = times[row["round"] - 1]
        cells = {r[:5]: r[5:] for r in a.report(iter(rows))}
        self.assertEqual(cells["idle", 0, "observed", "recovery_us", "skifflet_minus_docker"],
                         (5, -10, 0, 2))

    def test_incomplete_or_invalid_series(self):
        rows = list(example())
        for invalid in (rows[:-1], rows + [rows[0]], rows[::-1]):
            with self.assertRaises(ValueError):
                a.report(iter(invalid))
        for field, value in (("verified", False), ("elapsed_us", 59_999_999), ("host", "private"),
                             ("ready_us", []), ("workload_count", 99), ("recovery_us", None),
                             ("cpu_busy_ppm", True), ("controller_pss_kib", 0), ("systemd_count", 0)):
            with self.subTest(field=field), self.assertRaises(ValueError):
                a.report(iter([*rows[:-1], dict(rows[-1], **{field: value})]))
        with self.assertRaises(ValueError):
            a.unique_fields([("metric", 1), ("metric", 2)])


if __name__ == "__main__":
    unittest.main()
