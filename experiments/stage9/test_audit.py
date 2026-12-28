"""Negative controls for the evidence reader. No guest or root required."""

import csv
import unittest
from pathlib import Path

import audit


class EvidenceTests(unittest.TestCase):
    def test_numbering(self):
        lines = [
            f"stage2 {stream} {n}" for n in (1, 2, "end 2") for stream in ("out", "err")
        ]
        self.assertEqual(audit.sequence(lines), 2)
        for changed in (lines[1:], lines + lines[:1], lines[:-1], lines[::-1]):
            with self.assertRaises(ValueError):
                audit.sequence(changed)

    def test_duplicate_field(self):
        with self.assertRaises(ValueError):
            audit.fields("status=0\nstatus=42")

    def test_exact_result(self):
        raw = "kind=exited\nstatus=42\nresult=exit-code"
        good = {
            "source": "main",
            "kind": "exited",
            "status": "42",
            "code": 42,
            "service": "exit-code",
        }
        audit.verify_result("interrupt", raw, good)
        for delta in (
            {"source": "launcher"},
            {"code": 0},
            {"status": "0"},
            {"service": "success"},
        ):
            with self.assertRaises(ValueError):
                audit.verify_result("interrupt", raw, good | delta)

    def test_signal_is_not_a_code(self):
        raw = "kind=killed\nstatus=KILL\nresult=signal"
        good = {
            "source": "main",
            "kind": "killed",
            "status": "KILL",
            "code": None,
            "service": "signal",
        }
        audit.verify_result("limit-memory", raw, good)
        with self.assertRaises(ValueError):
            audit.verify_result("limit-memory", raw, good | {"code": 137})

    def test_public_matrix(self):
        with (Path(__file__).parent / "results/series.csv").open() as f:
            rows = list(csv.DictReader(f))
        self.assertEqual([r["case"] for r in rows], list(audit.CASES))
        for r in rows:
            case = r["case"]
            n = len(audit.CASES[case])
            self.assertEqual(int(r["attempts"]), n)
            self.assertEqual(int(r["instances"]), n - int(case in audit.NO_INSTANCE))
            self.assertEqual(int(r["cleaned"]), n - int(case == "conflict"))
            self.assertEqual(
                int(r["numbered_lines_per_stream"] or 0) > 0,
                case in ("stalled", "disabled"),
            )
