"""ADR 0092. Trusted single-sequencer lab storage and replication."""

import hashlib
import json
import re
import secrets
import sqlite3


def check(condition, reason):
    if not condition:
        raise ValueError(reason)


def digest(rows):
    return hashlib.sha256(json.dumps(rows, separators=(",", ":")).encode()).hexdigest()


def valid(value):
    return isinstance(value, str) and re.fullmatch("[a-f0-9]{32}", value)


class Store:
    def __init__(self, path, run, node, create):
        check(valid(run) and node in {"A", "B", "journal"}, "scope")
        if create:
            path.touch(mode=0o600, exist_ok=False)
        check(path.is_file() and not path.is_symlink(), "missing store")
        self.db = sqlite3.connect(
            path.resolve().as_uri() + "?mode=rw",
            uri=True,
            check_same_thread=node != "journal",
        )
        self.node = node
        self.run = run
        execute = self.db.execute
        check(execute("PRAGMA journal_mode=DELETE").fetchone() == ("delete",), "mode")
        execute("PRAGMA synchronous=EXTRA")
        execute("PRAGMA fullfsync=ON")
        execute("PRAGMA foreign_keys=ON")
        check(execute("PRAGMA synchronous").fetchone() == (3,), "sync")
        if create:
            with self.db:
                execute(
                    "CREATE TABLE authority(run TEXT PRIMARY KEY,node TEXT,epoch INTEGER,writer TEXT,boot TEXT)"
                )
                execute("INSERT INTO authority VALUES(?,?,0,'','')", (run, node))
                execute(
                    "CREATE TABLE orders(seq INTEGER PRIMARY KEY,k TEXT UNIQUE NOT NULL,body TEXT NOT NULL,receipt TEXT UNIQUE NOT NULL)"
                )
                execute(
                    "CREATE TABLE outbox(seq INTEGER PRIMARY KEY REFERENCES orders(seq),event TEXT UNIQUE NOT NULL)"
                )
        check(
            execute("SELECT run,node FROM authority").fetchall() == [(run, node)],
            "wrong store",
        )
        check(
            execute("PRAGMA integrity_check").fetchall() == [("ok",)]
            and not execute("PRAGMA foreign_key_check").fetchall(),
            "integrity",
        )
        self.rows()

    def rows(self):
        result = []
        for i, (seq, k, body, receipt, event) in enumerate(
            self.db.execute(
                "SELECT seq,k,body,receipt,event FROM orders LEFT JOIN outbox USING(seq) ORDER BY seq"
            ),
            1,
        ):
            check(
                seq == i and all(valid(v) for v in (k, body, receipt, event)),
                "broken order",
            )
            result.append([k, body, receipt, event])
        return result

    def grant(self):
        return list(
            self.db.execute("SELECT epoch,writer,boot FROM authority").fetchone()
        )

    def fence(self, grant):
        epoch, node, boot = grant
        check(
            type(epoch) is int and epoch > 0 and node in {"A", "B"} and valid(boot),
            "grant",
        )
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            old = self.grant()
            check(epoch > old[0] or grant == old, "stale grant")
            self.db.execute("UPDATE authority SET epoch=?,writer=?,boot=?", grant)

    def append(self, grant, offset, entries):
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            check(self.grant() == grant and grant[0] > 0, "stale grant")
            check(
                0 < len(entries) <= 4 and 0 <= offset <= 10000 - len(entries), "batch"
            )
            check(len(self.rows()) == offset, "gap")
            for i, (key, body, receipt, event) in enumerate(entries, offset + 1):
                check(all(valid(v) for v in (key, body, receipt, event)), "row")
                self.db.execute(
                    "INSERT INTO orders VALUES (?,?,?,?)", (i, key, body, receipt)
                )
                self.db.execute("INSERT INTO outbox VALUES (?,?)", (i, event))

    def assign(self, grant, key, body):
        check(self.node == "journal" and self.grant() == grant, "stale grant")
        rows = self.rows()
        for row in rows:
            if row[0] == key:
                check(row[1] == body, "key conflict")
                return row
        row = [key, body, secrets.token_hex(16), secrets.token_hex(16)]
        self.append(grant, len(rows), [row])
        return row


class Replica:
    """Only the private sequencer channel may apply or mirror a log entry."""

    def __init__(self, store, boot):
        self.store = store
        self.boot = boot

    def call(self, op, grant=None, offset=0, entries=None):
        db = self.store
        if op == "fence":
            check(grant[1] != db.node or grant[2] == self.boot, "wrong boot")
            db.fence(grant)
        elif op in ("write", "mirror", "replay"):
            if op == "write":
                check(grant[1:] == [db.node, self.boot], "wrong writer")
            elif op == "mirror":
                check(grant[1] != db.node, "wrong mirror")
            db.append(grant, offset, entries)
        else:
            check(op == "status", "operation")
        rows = db.rows()
        return [len(rows), digest(rows), db.grant()]


class Sequencer:
    """One process and one serialized caller for a fresh lab journal."""

    def __init__(self, journal, peers):
        check(
            journal.node == "journal" and journal.grant()[0] == 0,
            "fresh journal required",
        )
        self.journal = journal
        self.peers = peers
        self.floor = {"A": 0, "B": 0}
        self.ready = set()
        self.history = []

    def verify(self, node, status):
        size, root, grant = status
        rows = self.journal.rows()
        check(
            self.floor[node] <= size <= len(rows) and digest(rows[:size]) == root,
            "prefix mismatch",
        )
        check(grant[0] <= self.journal.grant()[0], "future epoch")
        self.floor[node] = size
        return size

    def sync(self, node, grant, mode="replay"):
        peer = self.peers[node]
        status = peer.call("status")
        cursor = self.verify(node, status)
        status = peer.call("fence", grant)
        check(self.verify(node, status) == cursor and status[2] == grant, "fence")
        rows = self.journal.rows()
        while cursor < len(rows):
            batch = rows[cursor : cursor + 4]
            status = peer.call(mode, grant, cursor, batch)
            check(
                self.verify(node, status) == cursor + len(batch) and status[2] == grant,
                "replication",
            )
            cursor += len(batch)
        self.ready.add(node)
        return cursor

    def elect(self, node):
        db = self.journal
        peer = self.peers[node]
        self.verify(node, peer.call("status"))
        grant = [db.grant()[0] + 1, node, peer.boot]
        db.fence(grant)
        self.ready.clear()
        self.sync(node, grant)
        self.history.append(grant)
        return grant

    def submit(self, grant, key, body):
        db = self.journal
        check(db.grant() == grant and grant[1] in self.ready, "stale grant")
        entry = db.assign(grant, key, body)
        node = grant[1]
        other = "B" if node == "A" else "A"
        self.sync(node, grant, "write")
        if other in self.ready:
            try:
                self.sync(other, grant, "mirror")
            except OSError:
                self.ready.discard(other)
        check(
            db.grant() == grant and self.peers[node].boot == grant[2], "retired reply"
        )
        return entry

    def order(self, key, body):
        grant = self.journal.grant()
        try:
            return self.submit(grant, key, body)
        except OSError:
            self.ready.discard(grant[1])
            alternate = "B" if grant[1] == "A" else "A"
            return self.submit(self.elect(alternate), key, body)
