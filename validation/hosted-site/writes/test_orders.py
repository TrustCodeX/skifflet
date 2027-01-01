import sqlite3
import tempfile
import unittest
from pathlib import Path

from exercise import controls, token
from orders import Replica, Sequencer, Store


class TestLink(Replica):
    blocked = False

    def call(self, *args):
        if self.blocked:
            raise OSError("withheld")
        try:
            return super().call(*args)
        except ValueError as error:
            if str(error) == "stale grant":
                return str(error)
            raise


class Stores(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)
        self.run = token()
        self.db = self.open_store("journal")
        self.peers = {n: TestLink(self.open_store(n), token()) for n in "AB"}
        self.s = Sequencer(self.db, self.peers)

    def open_store(self, n, create=True):
        store = Store(self.path / n, self.run, n, create)
        self.addCleanup(store.db.close)
        return store

    def test_controls_and_reopen(self):
        entries = controls(self.s)
        for n in ["journal", "A", "B"]:
            self.assertEqual(self.open_store(n, False).rows(), entries)

    def test_outbox_failure_rolls_back_order(self):
        a = self.s.elect("A")
        self.s.order(token(), token())
        event = self.db.rows()[0][3]
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.append(a, 1, [[token(), token(), token(), event]])
        self.assertEqual(len(self.db.rows()), 1)

    def test_no_peer_no_ack(self):
        self.s.elect("A")
        for p in self.peers.values():
            p.call = self.offline
        with self.assertRaises(OSError):
            self.s.order(token(), token())
        self.assertEqual(len(self.db.rows()), 1)

    def offline(self, *args):
        raise OSError("not reachable")

    def test_failure_after_commit(self):
        a = self.s.elect("A")
        self.s.sync("B", a)
        route = self.peers["A"].call

        def lose(op, *args):
            result = route(op, *args)
            if op == "write":
                raise OSError("lost after commit")
            return result

        self.peers["A"].call = lose
        key, body = token(), token()
        entry = self.s.order(key, body)
        self.assertEqual(self.s.order(key, body), entry)
        self.assertEqual(self.db.grant()[1], "B")
        for p in self.peers.values():
            self.assertEqual(p.store.rows(), [entry])

    def test_old_boot_and_wrong_writer(self):
        a = self.s.elect("A")
        with self.assertRaisesRegex(ValueError, "wrong writer"):
            self.peers["B"].call("write", a)
        self.peers["A"].boot = token()
        with self.assertRaisesRegex(ValueError, "wrong boot"):
            self.peers["A"].call("fence", a)

    def test_divergent_disk_never_repaired(self):
        a = self.s.elect("A")
        self.s.order(token(), token())
        self.peers["A"].store.db.execute("UPDATE orders SET body=?", (token(),))
        with self.assertRaisesRegex(ValueError, "prefix mismatch"):
            self.s.sync("A", a)

    def test_rollback_even_to_a_valid_prefix_fails(self):
        a = self.s.elect("A")
        self.s.order(token(), token())
        local = self.peers["A"].store
        with local.db:
            local.db.execute("DELETE FROM outbox")
            local.db.execute("DELETE FROM orders")
        with self.assertRaisesRegex(ValueError, "prefix mismatch"):
            self.s.sync("A", a)
