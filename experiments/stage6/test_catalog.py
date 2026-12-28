"""Unprivileged tests for the local catalog and its one-way boundary."""
from io import BytesIO
import json
import os
from pathlib import Path
import tempfile
import unittest

import catalog
from observe import snapshot, offer
from trial import ledger


def attempt(n=1, **updates):
    row = dict(service=list(catalog.PROVIDER[:4]), revision="stage5-v1",
               invocation=f"{n:032x}", workload=f"{n+100:032x}", instance=f"{n+200:032x}",
               state="running", exit_code=None)
    return {**row, **updates}


def frame(*rows, sequence=1):
    return dict(version=1, sequence=sequence, as_of_ns=1, attempts=list(rows))


def find(view, key):
    item, = [s for s in view["services"] if (*s["service"], s["revision"]) == key]
    return item


class CatalogTests(unittest.TestCase):
    def test_empty_and_missing_are_distinct(self):
        item = attempt(revision="other")
        view = catalog.project(frame(item))
        self.assertIsNone(find(view, (*catalog.PROVIDER[:4], "other"))["contract"])
        self.assertEqual(find(view, catalog.JOB)["contract"], dict(provides=[], uses=[]))
        self.assertFalse(find(view, catalog.PROVIDER)["attempts"])
        self.assertEqual(find(view, catalog.CLIENT)["contract"]["uses"][0]["target"],
                         list(catalog.PROVIDER[:4]))

    def test_creation_failure_has_no_instance(self):
        row = attempt(state="creation_failed", instance=None)
        self.assertIn("no instance", "\n".join(catalog.table(catalog.project(frame(row)))))
        with self.assertRaises(ValueError):
            catalog.project(frame(attempt(state="creation_failed")))

    def test_replacement_cannot_rewrite_history(self):
        old = attempt(state="exited", exit_code=0)
        new = attempt(3, workload=old["workload"])
        provider = find(catalog.project(frame(old, attempt(2), new)), catalog.PROVIDER)
        self.assertEqual([x["state"] for x in provider["attempts"]], ["exited", "running", "running"])
        self.assertFalse(provider["endpoints"])
        self.assertEqual(provider["readiness"], "unknown")

    def test_reject_cross_scope_and_unrecognized_fields(self):
        for i in range(3):
            row = attempt()
            row["service"][i] = "elsewhere"
            with self.assertRaises(ValueError):
                catalog.project(frame(row))
        for row in (attempt(token="secret"), attempt(endpoints=["example"]), attempt(instance=None),
                    attempt(exit_code=42), attempt(state="exited"), attempt(state="stopped"),
                    attempt(state="exited", exit_code=False), attempt(revision="../bad")):
            with self.assertRaises(ValueError):
                catalog.project(frame(row))

    def test_conflicting_identifiers(self):
        for field in ("invocation", "workload", "instance"):
            with self.assertRaises(ValueError):
                catalog.project(frame(attempt(), attempt(2, **{field: attempt()[field]})))

    def test_full_snapshots_can_skip_but_never_rewind(self):
        def read(numbers):
            text = "".join(json.dumps(frame(sequence=i)) + "\n" for i in numbers)
            return [v["sequence"] for v in catalog.snapshots(BytesIO(text.encode()))]
        self.assertEqual(read([1, 4]), [1, 4])
        for numbers in ([2, 2], [3, 1]):
            with self.assertRaises(ValueError):
                read(numbers)

    def test_reject_invalid_frames(self):
        line = json.dumps(frame()).encode()
        for raw in (line, line.replace(b'"version": 1', b'"version":1,"version":1') + b"\n",
                    line.replace(b'"version": 1', b'"version":2') + b"\n", b" " * 4096 + line + b"\n"):
            with self.assertRaises(ValueError):
                list(catalog.snapshots(BytesIO(raw)))

    def test_saturation_and_closed_reader(self):
        data = frame(*(attempt(n) for n in range(5)))
        r, w = os.pipe()
        try:
            os.set_blocking(w, False)
            self.assertTrue(offer(w, data))
            self.assertTrue(any(not offer(w, data) for _ in range(1024)))
            self.assertFalse(offer(w, {"too_big": "x" * 4096}))
        finally:
            os.close(r)
            os.close(w)
        r, w = os.pipe()
        os.close(r)
        try:
            self.assertFalse(offer(w, data))
        finally:
            os.close(w)
        self.assertFalse(offer(None, data))

    def test_ledger_boundaries(self):
        row = attempt()
        token = row["invocation"]
        intent = {**row, "reserved_instance": row["instance"], "boot": "b",
                  "unit": f"skifflet-{token}.service", "config": "private"}
        with tempfile.TemporaryDirectory() as tmp:
            db = ledger(Path(tmp) / "ledger")
            self.addCleanup(db.close)
            db.execute("INSERT INTO attempts(token,intent) VALUES (?,?)", (token, json.dumps(intent)))
            with self.assertRaisesRegex(ValueError, "uncommitted"):
                snapshot(db, {}, 1, "b")
            db.commit()
            with self.assertRaisesRegex(ValueError, "unresolved"):
                snapshot(db, {}, 1, "b")
            with db:
                db.execute("INSERT INTO bindings VALUES (?,?,1,'start','manager')", (token, row["instance"]))
            active = {token: [1, "manager", row["instance"]]}
            for current, boot in (({}, "b"), (active, "new"), ({token: [2, "manager", row["instance"]]}, "b")):
                with self.assertRaises(ValueError):
                    snapshot(db, current, 1, boot)
            self.assertEqual(snapshot(db, active, 1, "b")["attempts"], [row])
            self.assertFalse(db.in_transaction)
            db.close()
