"""Collector behavior under reordering, silence and scope violations."""
from dataclasses import replace
import unittest

from reports import Collector, Report
from scenarios import HOSTS, SCOPE, instance, send


class HostReports(unittest.TestCase):
    def setUp(self):
        self.c = Collector(SCOPE, HOSTS)
        self.row = instance("C")
        send(self.c, "C", 1, 1, "snapshot", self.row)

    def host(self, at=20):
        return dict(self.c.freeze(SCOPE, at).hosts)["C"]

    def test_duplicate_does_not_renew(self):
        old = self.host()
        self.assertEqual(send(self.c, "C", 20, 1, "snapshot", self.row), "ignored")
        self.assertEqual(self.host(), old)
        at_deadline = self.c.freeze(SCOPE, 31)
        self.assertEqual(at_deadline.uncertainty(old.placements[0]), "lease expired")
        self.assertEqual(at_deadline.rows("payments")[0].row, self.row)

    def test_gap_needs_full_snapshot(self):
        self.assertEqual(send(self.c, "C", 3, 3, "upsert", self.row), "gap")
        self.assertEqual(send(self.c, "C", 4, 2, "snapshot", self.row), "ignored")
        self.assertEqual(send(self.c, "C", 5, 4, "upsert", self.row), "gap")
        self.assertTrue(self.host().gap)
        self.assertEqual(self.host().placements[0].expires, 31)
        self.assertEqual(send(self.c, "C", 6, 5, "snapshot", self.row), "accepted")
        self.assertFalse(self.host().gap)

    def test_generation_and_old_removal(self):
        send(self.c, "C", 3, 1, "upsert", self.row, generation=2)
        self.assertTrue(self.host().gap)
        replacement = instance("C", "2")
        send(self.c, "C", 4, 2, "snapshot", replacement, generation=2)
        self.assertEqual(send(self.c, "C", 5, 99, "remove", remove=self.row.key), "ignored")
        self.assertEqual(send(self.c, "C", 6, 3, "remove", generation=2,
                              remove=replace(replacement.key, invocation="old")), "ignored")
        self.assertEqual(self.host().placements[0].row, replacement)
        self.assertEqual(self.host().reported_until, 34)
        send(self.c, "C", 7, 4, "remove", remove=replacement.key, generation=2)
        self.assertFalse(self.host().placements)

    def test_lease_is_per_instance(self):
        neighbor = instance("C", "2")
        send(self.c, "C", 10, 2, "upsert", neighbor)
        view = self.c.freeze(SCOPE, 31)
        self.assertEqual([view.uncertainty(p) for p in view.rows("payments")], ["lease expired", None])

    def test_disconnect_and_expiry_need_snapshot(self):
        self.c.disconnect(4)
        self.assertEqual(send(self.c, "C", 8, 2, "upsert", self.row), "gap")
        send(self.c, "C", 10, 3, "snapshot", self.row)
        self.assertEqual(send(self.c, "C", 40, 4, "upsert", self.row), "gap")
        send(self.c, "C", 41, 5, "snapshot", self.row)
        self.assertEqual(len(self.host(42).placements), 1)

    def test_no_foreign_writes_or_reads(self):
        foreign = ("example.test", "production", "shop")
        report = Report(SCOPE, "C", 1, 2, "snapshot", (self.row,))
        before = self.host()
        for principal, update in [
            ((SCOPE, "A"), report),
            ((foreign, "C"), report),
            ((SCOPE, "C"), replace(report, scope=foreign)),
            ((SCOPE, "C"), replace(report, rows=(instance("B"),))),
            ((SCOPE, "C"), replace(report, kind="remove", rows=(), remove=instance("B").key)),
        ]:
            with self.assertRaises(PermissionError):
                self.c.apply(principal, update, 2)
        with self.assertRaises(PermissionError):
            self.c.freeze(foreign, 20)
        self.assertEqual(self.host(), before)

    def test_bad_snapshot_is_atomic(self):
        before = self.host()
        for rows in ((self.row, self.row), (self.row, replace(self.row, key=replace(self.row.key, instance="x")))):
            with self.assertRaises(ValueError):
                send(self.c, "C", 5, 2, "snapshot", *rows)
        with self.assertRaises(ValueError):
            send(self.c, "C", 0, 2, "snapshot", self.row)
        self.assertEqual(self.host(), before)

    def test_frozen_view_survives_changes(self):
        prior = self.c.freeze(SCOPE, 2)
        send(self.c, "C", 4, 2, "snapshot", instance("C", "2"))
        self.assertEqual(prior.rows("payments")[0].row, self.row)
        self.assertNotEqual(prior.rows("payments")[0], self.host().placements[0])
