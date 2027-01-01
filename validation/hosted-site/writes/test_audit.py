import json
import unittest
from pathlib import Path

from audit import audit


class Replay(unittest.TestCase):
    def setUp(self):
        self.rows = [
            json.loads(line)
            for line in Path(__file__)
            .with_name("measurements.jsonl")
            .read_text()
            .splitlines()
        ]

    def marker(self, event):
        return next(r for r in self.rows if r["event"] == event)

    def test_complete(self):
        self.assertEqual(set(audit(self.rows)), {"A", "B"})

    def test_hidden_request(self):
        self.rows.remove(self.marker("ack"))
        with self.assertRaises(ValueError):
            audit(self.rows)

    def test_duplicate_receipt_count(self):
        self.marker("ack")["count"] = 2
        with self.assertRaisesRegex(ValueError, "receipt"):
            audit(self.rows)

    def test_retired_writer(self):
        next(r for r in self.rows if r.get("changed"))["writer"] = "A"
        with self.assertRaisesRegex(ValueError, "writer"):
            audit(self.rows)

    def test_replaced_missing_prefix(self):
        self.marker("prefix")["size"] = 0
        with self.assertRaisesRegex(ValueError, "prefix"):
            audit(self.rows)

    def test_missing_reconciliation(self):
        with self.assertRaisesRegex(ValueError, "incomplete"):
            audit(self.rows[:-1])

    def test_slow_ack(self):
        self.marker("ack")["ms"] = 15001
        with self.assertRaises(ValueError):
            audit(self.rows)

    def test_invented_catchup_count(self):
        self.marker("prefix")["total"] += 1
        self.marker("caught")["count"] += 1
        with self.assertRaisesRegex(ValueError, "catch-up boundary"):
            audit(self.rows)
