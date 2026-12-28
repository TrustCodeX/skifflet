"""Check the public trace without a guest, privileges or access to private records."""
import csv
import hashlib
import json
from pathlib import Path
import unittest

import audit
import catalog

ROOT = Path(__file__).resolve().parent
RESULTS = ROOT / "results"


class ReplayTests(unittest.TestCase):
    def setUp(self):
        self.frames = [json.loads(line) for line in (RESULTS / "online.jsonl").read_text().splitlines()]

    def test_public_replay(self):
        with (RESULTS / "online.jsonl").open("rb") as stream:
            views = list(catalog.snapshots(stream))
        self.assertEqual(len(views), len(audit.PLAN))
        for number, (frame, view) in enumerate(zip(self.frames, views, strict=True), 1):
            self.assertEqual(frame["sequence"], number)
            self.assertEqual(frame["as_of_ns"], number)
            for index, row in enumerate(frame["attempts"], 1):
                self.assertEqual(row["invocation"], f"a{index:031x}")
                self.assertEqual(row["workload"], f"b{index:031x}")
                self.assertEqual(row["instance"], None if index == 1 else f"c{index:031x}")
            audit.verify_view(frame, view)
        self.assertEqual(views[3]["services"], views[4]["services"])
        before = self.frames[3]["attempts"]
        after = self.frames[6]["attempts"]
        self.assertEqual(before[3], after[3])
        self.assertEqual(before[2]["instance"], after[2]["instance"])
        self.assertNotEqual(after[2]["instance"], after[4]["instance"])
        self.assertEqual([a["state"] for a in after[2:]], ["exited", "running", "running"])

    def test_tampering(self):
        frame = self.frames[6]
        for mutation in ("missing", "endpoint", "identity", "readiness", "revision"):
            view = catalog.project(frame)
            idle = next(s for s in view["services"] if s["service"][-1] == "idle")
            if mutation == "missing":
                idle["attempts"].pop()
            elif mutation == "endpoint":
                idle["endpoints"].append("unexpected")
            elif mutation == "identity":
                idle["attempts"][0]["instance"] = idle["attempts"][1]["instance"]
            elif mutation == "readiness":
                idle["readiness"] = "ready"
            else:
                idle["revision"] = "different"
            with self.subTest(mutation=mutation), self.assertRaises((ValueError, KeyError)):
                audit.verify_view(frame, view)

    def test_same_normalized_lifecycle(self):
        with (RESULTS / "trace.csv").open() as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual(len(rows), 38)
        for mode in audit.MODES:
            trace = [r for r in rows if r["mode"] == mode]
            for row, (name, step) in zip(trace[:9], audit.PLAN, strict=True):
                self.assertEqual(row["checkpoint"], name)
                self.assertEqual([int(row[k]) for k in ("attempts", "instances", "running", "exited")],
                                 [len(step), len(step) - 1, step.count("R"), step.count("X")])
            if mode in ("stalled", "disconnected"):
                self.assertEqual(trace[9]["checkpoint"], "resync")
                self.assertEqual(trace[9]["projected"], "1")
            self.assertEqual(sum(int(r["projected"]) for r in trace[:9]),
                             {"online": 9, "off": 0, "stalled": 0, "disconnected": 4}[mode])

    def test_reviewed_inputs(self):
        for line in (RESULTS / "trial.sha256").read_text().splitlines():
            digest, name = line.split()
            folder = ROOT.parent / "stage5" if name in ("common.py", "controller.py") else ROOT
            self.assertEqual(hashlib.sha256((folder / name).read_bytes()).hexdigest(), digest)
