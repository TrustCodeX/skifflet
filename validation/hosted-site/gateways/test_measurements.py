"""Replay public observations and exercise the rejection criteria."""

import json
import unittest
from collections import Counter
from pathlib import Path

from trial import audit


def load():
    trace = json.loads(Path(__file__).with_name("measurements.json").read_text())
    return trace["reads"], trace["events"]


class MeasuredPaths(unittest.TestCase):
    def test_real_pair(self):
        rows, events = load()
        report = audit(rows, events)
        self.assertEqual(report["served"], {"A": 48, "B": 48})
        self.assertEqual(report["retries"], 2)
        self.assertEqual(
            Counter(tuple(row["attempts"][-1][:2]) for row in rows),
            {(n, k): 24 for n in "AB" for k in "AB"},
        )
        for i, lost in enumerate("AB"):
            cut = report["cuts"][i]
            self.assertEqual(cut["lost"], lost)
            self.assertEqual(cut["reads"], 34)
            retry = [
                r
                for r in rows
                if r["attempts"][0][:2] == [lost, "ConnectionResetError"]
            ]
            self.assertEqual(len(retry), 1)
            self.assertLessEqual(events[i * 5 + 1]["at"], retry[0]["start"])
            self.assertLess(retry[0]["end"], events[i * 5 + 2]["at"])

    def test_reject_damaged_trace(self):
        for change in (
            lambda r, e: e.pop(),
            lambda r, e: r[5].update(code=503),
            lambda r, e: r[10]["attempts"].append(r[10]["attempts"][0]),
            lambda r, e: r[12].update(up=["A", "B"]),
            lambda r, e: r[20]["attempts"][-1].__setitem__(1, "other"),
            lambda r, e: r[22].update(start=25),
            lambda r, e: r[50].update(probes=[False, False]),
            lambda r, e: e[7].update(at=e[6]["at"] + 20),
            lambda r, e: e[9].update(at=e[7]["at"] + 61),
        ):
            rows, events = load()
            change(rows, events)
            with self.assertRaises(ValueError):
                audit(rows, events)


if __name__ == "__main__":
    print(json.dumps(audit(*load()), indent=2))
