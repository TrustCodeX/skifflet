"""Checks for identity changes and counterexamples in observed rollout windows."""

import unittest

from audit import audit


def sample():
    start = {
        "eligible": ["A", "B"],
        "sources": {
            host: {"instance": host, "revision": "r"} for host in ("A", "B")
        },
    }
    rows = [
        {"status": 200, "served": "B", "eligible": "B", "still": "B", "state": state}
        for state in ["expired", "expired", "expired", "ready"]
    ]
    rows.extend(
        {"status": 200, "served": host, "eligible": "AB", "still": "AB"}
        for host in "ABABABAB"
    )
    return [start, *rows, start]


class Window(unittest.TestCase):
    def test_recovery_and_replacement(self):
        data = sample()
        self.assertEqual(audit(data, "A", False)["peer_only"], 4)
        with self.assertRaises(ValueError):
            audit(data, "A", True)
        data[-1] = {
            "eligible": ["A", "B"],
            "sources": {
                "A": {"instance": "new", "revision": "r"},
                "B": data[0]["sources"]["B"],
            },
        }
        self.assertEqual(audit(data, "A", True)["successful"], 12)
        with self.assertRaises(ValueError):
            audit(data, "A", False)

    def test_invalid_service_or_evidence(self):
        for index, change in (
            (1, {"status": 503}),
            (2, {"served": "A"}),
            (2, {"still": ""}),
            (4, {"state": "expired"}),
            (-2, {"served": "A"}),
        ):
            rows = sample()
            rows[index].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                audit(rows, "A", False)
