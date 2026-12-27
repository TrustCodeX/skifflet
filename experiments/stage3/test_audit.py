"""Regression tests for the offline verifier. No root access or VM required."""
import tempfile
import unittest
from pathlib import Path

import audit


class Trace(unittest.TestCase):
    def setUp(self):
        self.receipt = "a" * 32
        self.trace = [
            dict(action=name, rc=rc, state=state, result=None if i < 3 else [self.receipt, 42], runtime=runtime)
            for i, (name, rc, state, runtime) in enumerate(audit.STEPS + audit.CONFLICT)
        ]

    def verify(self):
        audit.trace_ok(self.trace, self.receipt, 42, True)

    def test_both_paths(self):
        self.verify()
        audit.trace_ok(self.trace[:-2], self.receipt, 42, False)

    def test_unobserved_death(self):
        self.trace[2]["rc"] = 1
        with self.assertRaises(ValueError):
            self.verify()

    def test_success_invented_while_unknown(self):
        self.trace[1]["result"] = [self.receipt, 0]
        with self.assertRaises(ValueError):
            self.verify()

    def test_uncommitted_result_survived(self):
        self.trace[2]["result"] = [self.receipt, 42]
        with self.assertRaises(ValueError):
            self.verify()

    def test_lost_committed_result(self):
        self.trace[3]["result"] = None
        with self.assertRaises(ValueError):
            self.verify()

    def test_replaced_receipt_with_same_exit(self):
        self.trace[7]["result"] = ["b" * 32, 42]
        with self.assertRaises(ValueError):
            self.verify()

    def test_runtime_deleted_early_or_left_behind(self):
        for index in (4, 5):
            self.trace[index]["runtime"] = not self.trace[index]["runtime"]
            with self.assertRaises(ValueError):
                self.verify()
            self.trace[index]["runtime"] = not self.trace[index]["runtime"]

    def test_automatic_release_from_quarantine(self):
        self.trace[-1]["state"] = "done"
        with self.assertRaises(ValueError):
            self.verify()

    def test_removed_failure_checkpoint(self):
        self.trace.pop(4)
        with self.assertRaises(ValueError):
            self.verify()

    def test_conflict_changed_exit(self):
        self.trace[-1]["result"] = [self.receipt, 7]
        with self.assertRaises(ValueError):
            self.verify()


class Evidence(unittest.TestCase):
    def test_duplicate_field(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "result"
            path.write_text("status=0\nstatus=42\n")
            with self.assertRaisesRegex(ValueError, "duplicate"):
                audit.record(path)

    def test_invalid_id(self):
        with self.assertRaisesRegex(ValueError, "identifier"):
            audit.audit("../other")


if __name__ == "__main__":
    unittest.main()
