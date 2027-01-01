"""Synthetic inputs exercise the parser, never the isolation boundary."""

import json
import tempfile
import unittest
from pathlib import Path

from audit import CASES, read, reserve, summarize


def observations():
    for hot, cold in (("a", "b"), ("b", "a")):
        for role in ("diagnostic", "static"):
            yield {"kind": "isolation", "side": hot, "controls": True, "role": role}
        for case in CASES:
            key = hot + "-" + case
            samples = 135 if case == "memory" else 121
            yield {
                "side": cold,
                "kind": "neighbor",
                "case": key,
                "samples": samples,
                "latencies": [1] * samples,
                "maximum_ms": 1,
                "elapsed": samples - 0.9,
            }
            details = {
                "cpu": {"response": "busy", "events": 1250},
                "tasks": {"response": "capped", "events": 1, "tasks": 32},
                "memory": {"response": "oom", "events": 1, "memory": 50 << 20},
                "blocks": {"errno": 28, "blocks": 0, "inodes": 1},
                "inodes": {"errno": 28, "inodes": 0, "blocks": 5},
                "io": {"configured": True, "seconds": 127, "written": 30 * (4 << 20)},
            }
            yield {
                "side": hot,
                "kind": "pressure",
                "case": key,
                "elapsed": 130,
                "tasks": 1,
                "memory": 2 << 20,
                "limited": True,
                **details[case],
            }


class AuditTests(unittest.TestCase):
    def test_complete_cohort_is_not_launch_authority(self):
        result = summarize(observations())
        self.assertEqual(result["samples"], 1480)
        self.assertEqual(result["paid_launch"], "blocked")

    def test_reserve(self):
        rows = [f"00:{i // 60:02}:{i % 60:02} free 5500" for i in range(1550)]
        self.assertEqual(reserve(["23:59:59 free 5400", *rows])["seconds"], 1550)
        for bad in (
            rows[0:80],
            rows[:20] + rows[26:],
            rows + ["lost"],
            rows + ["00:25:50 free 3199"],
            rows + [rows[0]],
        ):
            with self.assertRaises(ValueError):
                reserve(bad)

    def test_log_envelope(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "serial"
            event = next(observations())
            record = "S84-json " + json.dumps(event) + "\n"
            done = "S84-complete\n"
            path.write_text(record + done)
            self.assertEqual(list(read(path, "a")), [event])
            with self.assertRaises(ValueError):
                list(read(path, "b"))
            for invalid in (
                record,
                "S84-ABORT\n" + record + done,
                done + record,
                record + done * 2,
            ):
                path.write_text(invalid)
                with self.assertRaises(ValueError):
                    list(read(path, "a"))

    def test_missing_or_duplicate(self):
        rows = list(observations())
        for index in range(len(rows)):
            with self.assertRaises(ValueError):
                summarize(rows[:index] + rows[index + 1 :])
            with self.assertRaises(ValueError):
                summarize(rows + [rows[index]])

    def test_false_positive_controls(self):
        for case, field, value in [
            ("cpu", "events", 0),
            ("memory", "response", "missing"),
            ("tasks", "tasks", 31),
            ("blocks", "inodes", 0),
            ("inodes", "errno", 1),
            ("io", "written", 32 * (4 << 20)),
            ("io", "written", 1),
            ("blocks", "blocks", 3),
            ("cpu", "memory", 65 << 20),
            ("memory", "tasks", 33),
            ("io", "seconds", 100),
            ("cpu", "limited", False),
        ]:
            rows = list(observations())
            row = next(
                r
                for r in rows
                if r.get("case") == "b-" + case and r["kind"] == "pressure"
            )
            row[field] = value
            with self.assertRaises(ValueError):
                summarize(rows)

    def test_wrong_or_missing_neighbor(self):
        for field, value in [
            ("side", "a"),
            ("samples", 120),
            ("elapsed", 110),
            ("latencies", [1] * 120 + [5000]),
            ("maximum_ms", 0),
        ]:
            rows = list(observations())
            rows[2][field] = value
            with self.assertRaises(ValueError):
                summarize(rows)
