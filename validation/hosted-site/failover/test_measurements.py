"""Replay the anonymized ADR 0089 trace against the original acceptance gates."""

import json
import unittest
from pathlib import Path

from exercise import audit


def expand(row):
    (
        start,
        end,
        latency,
        code,
        node,
        body,
        instance,
        a,
        b,
        retries,
        unavailable,
        count_a,
        count_b,
    ) = row
    return {
        "start": start,
        "end": end,
        "latency": latency,
        "code": code,
        "data": {"node": node, "body": body, "instance": instance},
        "eligible": {n: v for n, v in zip("AB", (a, b), strict=True) if v is not None},
        "retries": retries,
        "unavailable": unavailable,
        "served": {"A": count_a, "B": count_b},
    }


def replay():
    trace = json.loads(Path(__file__).with_name("measurements.json").read_text())
    return audit(
        trace["initial"],
        list(map(expand, trace["reads"])),
        trace["events"],
        trace["final"],
    )


class Measurements(unittest.TestCase):
    def test_recorded_guest_cuts(self):
        result = replay()
        self.assertEqual(result["served"], {"A": 76, "B": 69})
        self.assertEqual(result["retries"], 2)
        self.assertEqual([r["lost"] for r in result["cuts"]], ["A", "B"])


if __name__ == "__main__":
    print(json.dumps(replay(), indent=2))
