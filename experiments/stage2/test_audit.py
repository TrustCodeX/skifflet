"""Unprivileged tests. No VM, system bus or real journal needed."""
import copy
from pathlib import Path
import sqlite3
import tempfile
import unittest

import audit


class Streams(unittest.TestCase):
    def setUp(self):
        self.windows = [(15, 75), (85, 145)]
        self.entries = [[10 * n, f"stage2 {stream} {n}"] for n in range(1, 16)
                        for stream in ("out", "err")]
        self.entries += [[160, f"stage2 {stream} end 15"] for stream in ("out", "err")]

    def test_complete(self):
        self.assertEqual(audit.sequences(self.entries, self.windows), 15)

    def test_missing_line_on_either_stream(self):
        for n in (8, 9):
            with self.assertRaises(ValueError):
                audit.sequences(self.entries[:n] + self.entries[n + 1:], self.windows)

    def test_replay_with_unchanged_count(self):
        self.entries[10][1] = self.entries[8][1]
        with self.assertRaisesRegex(ValueError, "sequence"):
            audit.sequences(self.entries, self.windows)

    def test_reorder_with_unchanged_count(self):
        self.entries[6], self.entries[8] = self.entries[8], self.entries[6]
        with self.assertRaises(ValueError):
            audit.sequences(self.entries, self.windows)

    def test_missing_tail_on_both_streams(self):
        with self.assertRaisesRegex(ValueError, "tail"):
            audit.sequences(self.entries[:-2], self.windows)

    def test_missing_final_data_with_valid_end_markers(self):
        with self.assertRaisesRegex(ValueError, "final count"):
            audit.sequences(self.entries[:-4] + self.entries[-2:], self.windows)

    def test_unsustained_progress_during_either_loss(self):
        for windows in ([(15, 60), (85, 145)], [(15, 75), (85, 130)]):
            with self.assertRaisesRegex(ValueError, "offline"):
                audit.sequences(self.entries, windows)

    def test_no_online_progress_between_losses(self):
        with self.assertRaisesRegex(ValueError, "online"):
            audit.sequences(self.entries, [(15, 75), (76, 145)])

    def test_no_progress_after_second_loss(self):
        with self.assertRaisesRegex(ValueError, "after recovery"):
            audit.sequences(self.entries, [(15, 75), (85, 155)])

    def test_unpaired_tail(self):
        data = copy.deepcopy(self.entries)
        data.pop(-3)
        data[-1][1] = "stage2 err end 14"
        with self.assertRaisesRegex(ValueError, "unpaired"):
            audit.sequences(data, [(15, 75), (85, 135)])

    def test_no_rewriting_timestamps(self):
        self.entries[17][0] = 60
        with self.assertRaisesRegex(ValueError, "backwards"):
            audit.sequences(self.entries, self.windows)


class Evidence(unittest.TestCase):
    def test_missing_db_cannot_create_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(sqlite3.OperationalError):
                audit.read_db(Path(tmp))
            self.assertFalse((Path(tmp) / "state.db").exists())

    def test_duplicate_record_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "record"
            path.write_text("pid=100\npid=101\n")
            with self.assertRaisesRegex(ValueError, "duplicate"):
                audit.read_record(path)

    def test_reject_path_as_series(self):
        with self.assertRaisesRegex(ValueError, "invalid series"):
            audit.audit("../other")


if __name__ == "__main__":
    unittest.main()
