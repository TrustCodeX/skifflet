import csv
import tempfile
import unittest
from pathlib import Path

from continuity import HEADER, PHASES, SCOPES, compare


class ContinuityTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.run_id = "a" * 32
        self.rows = []
        for scope in SCOPES:
            for version in ("v1", "v2"):
                n = len(self.rows) + 1
                self.rows.append([self.run_id, scope, version, f"{n:032x}", f"{n:064x}", f"{n+10:032x}"])
        self.write("ack", self.rows)
        for phase in PHASES:
            self.write(phase, reversed(self.rows))

    def write(self, phase, rows):
        with (self.directory / (phase + ".csv")).open("w", newline="") as f:
            csv.writer(f).writerows([HEADER, *rows])

    def test_order_is_irrelevant(self):
        self.assertEqual(compare(self.directory, self.run_id), 8)

    def test_every_phase_required(self):
        for phase in PHASES:
            path = self.directory / (phase + ".csv")
            path.unlink()
            with self.assertRaises(FileNotFoundError):
                compare(self.directory, self.run_id)
            self.write(phase, self.rows)

    def test_missing_duplicated_or_incomplete_even_in_reference(self):
        for rows in ([], self.rows[:-1], self.rows + self.rows[:1]):
            self.write("ack", rows)
            with self.assertRaises(ValueError):
                compare(self.directory, self.run_id)

    def test_correct_counts_cannot_hide_swapped_scope_or_corruption(self):
        for column, value in enumerate(["b"*32, "b-live", "v2", "e"*32, "f"*64, self.rows[1][5]]):
            rows = [row.copy() for row in self.rows]
            rows[0][column] = value
            if column == 1:
                rows[2][column] = "a-live"
            self.write("restored", rows)
            with self.assertRaises(ValueError):
                compare(self.directory, self.run_id)
