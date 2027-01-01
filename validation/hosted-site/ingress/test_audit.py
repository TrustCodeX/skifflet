import json
import unittest
from collections import Counter
from pathlib import Path

from audit import audit


def load(name):
    return json.loads(Path(__file__).with_name(name + ".json").read_text())


class Replay(unittest.TestCase):
    def setUp(self):
        self.data = load("measurements")
        self.rows = self.data["reads"]

    def test_interrupted_series_cannot_qualify(self):
        interrupted = load("interrupted")
        self.assertEqual(
            Counter(r[4] for r in interrupted["reads"]),
            {"ok": 141, "transport": 36, "http": 296},
        )
        with self.assertRaises(ValueError):
            audit(interrupted)

    def test_pair(self):
        self.assertEqual(
            audit(self.data),
            {
                "reads": 192,
                "failures": 0,
                "cuts": {
                    "A": {
                        "handoff": 238,
                        "successful": 35,
                        "streak": 35,
                        "recovery": 37943,
                    },
                    "B": {
                        "handoff": 504,
                        "successful": 36,
                        "streak": 36,
                        "recovery": 39848,
                    },
                },
            },
        )

    def test_retired_owner(self):
        self.rows[22][-1] = "A1"
        with self.assertRaisesRegex(ValueError, "retired"):
            audit(self.data)

    def test_idle_cut(self):
        self.rows[15][-1] = "B1"
        with self.assertRaisesRegex(ValueError, "idle cut"):
            audit(self.data)

    def test_missing_sample(self):
        del self.rows[30]
        with self.assertRaisesRegex(ValueError, "gap"):
            audit(self.data)

    def test_streak_broken(self):
        self.rows[33][3:] = [502, "http", None]
        with self.assertRaisesRegex(ValueError, "streak"):
            audit(self.data)

    def test_visible_failure_kept(self):
        self.rows[5][3:] = [502, "http", None]
        self.assertEqual(audit(self.data)["failures"], 1)

    def test_bad_challenge(self):
        self.rows[5][3:] = [200, "challenge", None]
        with self.assertRaisesRegex(ValueError, "evidence failure"):
            audit(self.data)

    def test_missing_recovery(self):
        for row in self.rows:
            if row[-1] == "B2":
                row[-1] = "A2"
        with self.assertRaisesRegex(ValueError, "recovery"):
            audit(self.data)

    def test_long_gap_after_return(self):
        for row in self.rows[-4:]:
            row[3:] = [502, "http", None]
        with self.assertRaisesRegex(ValueError, "gap"):
            audit(self.data)
