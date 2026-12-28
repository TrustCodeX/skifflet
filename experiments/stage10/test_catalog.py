"""Unprivileged identity, scope, replay and uncertainty regressions."""

import csv
import json
import unittest
from dataclasses import replace
from pathlib import Path

import reader
from receiver import Frame, Identity, Receiver, Replica, Synthetic

HERE = Path(__file__).resolve().parent
SCOPE = reader.scenarios.SCOPE
PRINCIPAL = (SCOPE, "B")


class Reports(unittest.TestCase):
    def setUp(self):
        self.c = Receiver(SCOPE, ["B", "C"])
        self.row = Replica(
            Identity("B", "payments", "id", "run"),
            "v1",
            (),
            frozenset(),
            workload="replica",
        )
        self.start = Frame(SCOPE, "B", 1, 1, "snapshot", (self.row,))
        self.assertEqual(self.c.apply(PRINCIPAL, self.start, 1), "accepted")

    def update(self, seq, kind="upsert", row=None, **kw):
        data = replace(
            self.start, sequence=seq, kind=kind, rows=(row or self.row,), **kw
        )
        return self.c.apply(PRINCIPAL, data, seq)

    def test_frozen_leases(self):
        past = self.c.freeze(SCOPE, 1)
        self.assertEqual(self.c.apply(PRINCIPAL, self.start, 20), "ignored")
        self.assertEqual(
            self.c.freeze(SCOPE, 31).uncertainty(past.rows("payments")[0]),
            "lease expired",
        )
        self.assertEqual(
            self.update(2, row=replace(self.row, revision="v2")), "quarantine"
        )
        self.assertFalse(past.missing() == self.c.freeze(SCOPE, 3).missing())

    def test_same_cursor_conflict(self):
        self.assertEqual(
            self.update(1, "snapshot", replace(self.row, draining=True)), "quarantine"
        )
        self.assertEqual(self.update(2), "gap")
        self.assertEqual(self.update(3, "snapshot"), "accepted")

    def test_both_binding_directions(self):
        for n, key in enumerate(
            [
                replace(self.row.key, invocation="other"),
                replace(self.row.key, instance="other"),
            ]
        ):
            row = replace(self.row, key=key)
            self.assertEqual(self.update(2 + 3 * n, row=row), "quarantine")
            self.assertEqual(self.update(3 + 3 * n, "snapshot", row), "quarantine")
            self.assertEqual(self.update(4 + 3 * n, "snapshot"), "accepted")
        self.assertEqual(
            self.update(
                8, "snapshot", replace(self.row, workload="other"), generation=2
            ),
            "quarantine",
        )

    def test_removal_and_resurrection(self):
        remove = replace(
            self.start, sequence=2, kind="remove", rows=(), remove=self.row.binding
        )
        self.assertEqual(self.c.apply(PRINCIPAL, remove, 2), "accepted")
        self.assertEqual(self.update(3, "snapshot", generation=2), "quarantine")
        self.assertFalse(self.c.freeze(SCOPE, 3).rows("payments"))
        for n, k in enumerate(
            (
                replace(self.row.key, instance="next"),
                replace(self.row.key, invocation="next"),
            )
        ):
            self.assertEqual(
                self.update(n + 4, "snapshot", replace(self.row, key=k), generation=2),
                "quarantine",
            )

    def test_wrong_principal_cannot_dirty_coverage(self):
        view = self.c.freeze(SCOPE, 1)
        with self.assertRaises(PermissionError):
            self.c.apply((SCOPE, "C"), self.start, 2)
        with self.assertRaises(PermissionError):
            self.c.freeze(("example.test", "other", "shop"), 2)
        self.assertEqual(view, self.c.freeze(SCOPE, 1))

    def test_stale_remove(self):
        row = replace(
            self.row, key=replace(self.row.key, instance="new", invocation="next")
        )
        self.assertEqual(self.update(2, "snapshot", row), "accepted")
        remove = replace(
            self.start, sequence=3, kind="remove", rows=(), remove=self.row.binding
        )
        self.assertEqual(self.c.apply(PRINCIPAL, remove, 10), "ignored")
        host = self.c.hosts["B"]
        self.assertEqual((host.placements[0].row, host.reported_until), (row, 32))

    def test_partial_and_gaps(self):
        self.assertEqual(self.update(2, "snapshot", complete=False), "gap")
        self.assertEqual(self.update(3), "gap")
        self.assertEqual(self.c.hosts["B"].placements[0].expires, 31)
        self.assertEqual(self.update(4, "snapshot"), "accepted")
        self.assertEqual(self.update(6), "gap")
        self.assertEqual(self.update(7, "snapshot"), "accepted")

    def test_terminal_identity(self):
        self.assertEqual(self.update(2, row=replace(self.row, live=False)), "accepted")
        self.assertEqual(self.update(3), "quarantine")

    def test_scope_wide_history(self):
        other = replace(self.row, key=replace(self.row.key, host="C"))
        self.assertEqual(
            self.c.apply((SCOPE, "C"), replace(self.start, host="C", rows=(other,)), 2),
            "quarantine",
        )
        self.assertEqual(len(self.c.freeze(SCOPE, 2).rows("payments")), 1)


class Analysis(unittest.TestCase):
    def test_stage6_adapter(self):
        c = Receiver(reader.LOCAL, ["local"])
        rows = []
        for line in (
            (HERE.parent / "stage6/results/online.jsonl").read_text().splitlines()
        ):
            old = json.loads(line)
            with self.assertRaises(ValueError):
                reader.decode(old)
            data = reader.adapt_legacy(old)
            rows.append(reader.project(data, c, old["sequence"]))
        self.assertEqual(len(rows), 9)
        self.assertEqual(rows[-1]["attempts"][1]["exit_code"], 42)
        self.assertIsNone(rows[0]["attempts"][0]["instance"])
        self.assertEqual(len(rows[-1]["instances"]), 4)
        self.assertTrue(
            all(
                x["readiness"] == "unknown" and not x["endpoints"]
                for x in rows[-1]["instances"]
            )
        )

    def test_reject_fields_and_disclosure(self):
        old = json.loads(
            (HERE.parent / "stage6/results/online.jsonl").read_text().splitlines()[0]
        )
        for attr in (
            {"scope": ["example.test", "prod", "fixtures"]},
            {"schema": "v0"},
            {"coverage": "partial"},
            {"secret": "x"},
        ):
            with self.assertRaises(ValueError):
                reader.decode(reader.adapt_legacy(old) | attr)
        frame = reader.adapt_legacy(old)
        frame["attempts"][0]["pid"] = 1
        with self.assertRaises(ValueError):
            reader.decode(frame)

    def test_original_matrix(self):
        with (HERE.parent / "stage7/results/impact.csv").open() as f:
            expected = list(csv.reader(f))[1:]
        actual = []
        for case in reader.scenarios.CASES:
            host = next(row[1] for row in expected if row[0] == case)
            for answer in reader.synthetic(case, host)["answers"]:
                actual.append([case, host, *reader.replay.fields(answer)])
        self.assertEqual(len(actual), 92)
        self.assertEqual(actual, expected)

    def test_unknown_before_explicit_exclusion(self):
        v = reader.scenarios.scenario("baseline", Synthetic)
        hosts = dict(v.inventory.hosts)
        p = hosts["C"].placements[0]

        def evaluate(**kwargs):
            new = replace(p, row=replace(p.row, **kwargs))
            changed = hosts | {"C": replace(hosts["C"], placements=(new,))}
            view = replace(
                v, inventory=replace(v.inventory, hosts=tuple(sorted(changed.items())))
            )
            return reader.replay.report("baseline", ["B"], "A", view=view)["answers"][
                0
            ]["after"]

        for changes in (
            {"readings": ()},
            {"intervals": ()},
            {"live": None},
            {"draining": None},
            {"readings": tuple(replace(r, expires=100) for r in p.row.readings)},
        ):
            self.assertEqual(evaluate(**changes)["state"], "unknown")
        readings = tuple(replace(r, ready=False) for r in p.row.readings)
        self.assertEqual(evaluate(readings=readings)["state"], "blocked")
        self.assertEqual(evaluate()["state"], "available")

    def test_local_projection_retains_uncertainty(self):
        c = Receiver(reader.LOCAL, ["local"])
        view = reader.project(
            {
                "schema": reader.SCHEMA,
                "host": "local",
                "scope": list(reader.LOCAL),
                "generation": 1,
                "sequence": 1,
                "kind": "snapshot",
                "coverage": "complete",
                "observed_ns": 1,
                "attempts": [
                    {
                        "invocation": "a" * 32,
                        "instance": "b" * 32,
                        "workload": "checkout-a",
                        "service": "checkout",
                        "revision": "v1",
                        "phase": "running",
                        "exit_code": None,
                        "drain": "unknown",
                        "liveness": "live",
                        "interfaces": [],
                        "endpoints": [],
                        "endpoint_coverage": "unknown",
                    }
                ],
            },
            c,
            2,
        )
        answer = reader.local_impact(view)["answers"][0]
        self.assertEqual(answer["impact"], "unknown")
        self.assertEqual(answer["leaving"], ["b" * 32])
        self.assertIn("consumer placement", answer["missing"])
        self.assertIn("caller path", answer["missing"])

    def test_history_budget_is_atomic(self):
        c = Receiver(SCOPE, ["B"])
        for n in range(257):
            key = Identity("B", "payments", f"id-{n}", f"run-{n}")
            row = Replica(key, "v1", (), frozenset(), workload="replica")
            status = c.apply(
                PRINCIPAL, Frame(SCOPE, "B", 1, n + 1, "snapshot", (row,)), n + 1
            )
            self.assertEqual(status, "accepted" if n < 256 else "gap")
        prior = c.hosts["B"]
        self.assertTrue(prior.gap)
        self.assertEqual(prior.placements[0].row.key.instance, "id-255")
        self.assertEqual(prior.placements[0].expires, 286)

    def test_public_totals(self):
        with (HERE / "results/trace.csv").open() as f:
            data = {
                r.pop("mode"): {k: int(v) for k, v in r.items()}
                for r in csv.DictReader(f)
            }
        self.assertEqual(set(data), {"off", "online", "disconnected", "stalled"})
        for r in data.values():
            self.assertEqual(
                (r["checkpoints"], r["attempts"], r["instances"]), (9, 5, 4)
            )
        self.assertEqual(sum(r["read"] + r["fresh"] for r in data.values()), 15)
        self.assertEqual(data["stalled"]["full"] + data["stalled"]["accepted"], 9)
        self.assertGreater(data["stalled"]["full"], 0)
        self.assertEqual(data["disconnected"]["disconnected"], 5)
