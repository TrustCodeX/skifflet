"""Local controls only. A passing test cannot qualify a guest."""

import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from pathlib import Path

from audit import compare, extract, parse, stages
from rebuild import (
    BASE,
    TOTAL,
    digest,
    emit,
    export,
    read,
    recover,
    restore,
    verify,
    write,
)

RUN = "ab" * 16


class Backup(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name).resolve()
        self.target = self.folder / "db"
        source = self.folder / "orders"
        self.log = self.folder / "source.log"
        with self.log.open("w") as out, redirect_stdout(out):
            print("S84-boot\nS84-verified")
            self.witness = export(source, RUN)
            info = {
                k: digest(k)
                for k in (
                    "vm",
                    "disk",
                    "boot",
                    "engine",
                    "revision",
                    "generation",
                    "image",
                    "instance",
                )
            }
            info.update(receipts=digest(self.witness), run=RUN, mode="source")
            emit("ready", info)
            emit("stable", 21)
            print("S84-complete")
        extract(self.folder, RUN)
        self.a, self.parts = parse(self.log, "source", RUN)

    def test_restore_and_reopen(self):
        with redirect_stdout(io.StringIO()):
            recover(self.folder / "export", self.target, RUN)
        with closing(sqlite3.connect(self.target)) as db:
            self.assertEqual(len(read(db)), TOTAL)
            db.execute("DELETE FROM outbox")
            db.commit()
        with self.assertRaises(ValueError):
            verify(self.target, self.witness)

    def test_reject_before_creation(self):
        base, tail, w = self.parts
        for parts in (
            (base[:-1], tail, w),
            (base, tail[1:], w),
            (base, tail + tail, w),
            (base, tail[::-1], w),
            (base, tail, w[:-1]),
            (base, tail, w[::-1]),
        ):
            with self.assertRaises(ValueError):
                restore(self.target, RUN, *parts)
            self.assertFalse(self.target.exists())
        for column in range(5):
            parts = json.loads(json.dumps(self.parts))
            parts[1][0][column] = parts[0][0][column] if column != 1 else "cd" * 16
            with self.assertRaises(ValueError):
                restore(self.target, RUN, *parts)
            self.assertFalse(self.target.exists())

    def test_existing_destination(self):
        self.target.write_bytes(b"untouched")
        with self.assertRaises(FileExistsError):
            restore(self.target, RUN, *self.parts)
        self.assertEqual(self.target.read_bytes(), b"untouched")

    def test_transaction_rollback(self):
        restore(self.target, RUN, *self.parts)
        with closing(sqlite3.connect(self.target)) as db:
            with self.assertRaises(sqlite3.IntegrityError):
                write(db, [TOTAL, RUN, "extra", "message", self.witness[0][-1]])
            self.assertEqual(len(read(db)), TOTAL)

    def test_reject_wrong_run_or_missing_receipt(self):
        with self.assertRaises(ValueError):
            parse(self.log, "source", "ed" * 16)
        lines = self.log.read_text().splitlines()
        del lines[BASE]
        self.log.write_text("\n".join(lines))
        with self.assertRaises(ValueError):
            parse(self.log, "source", RUN)

    def test_reject_identity_reuse_and_drift(self):
        keys = ("vm", "disk", "boot", "engine", "generation", "instance")
        b = self.a | {key: digest("new" + key) for key in keys}
        compare(self.a, b)
        for key in keys:
            with self.assertRaises(ValueError):
                compare(self.a, b | {key: self.a[key]})
        for key in ("receipts", "revision", "image", "run"):
            with self.assertRaises(ValueError):
                compare(self.a, b | {key: "different"})

    def test_external_monitor_rejects_missing_stages_and_low_memory(self):
        path = self.folder / "guard"
        lines = []
        for second in range(30):
            step = {
                1: "start",
                2: "rejected",
                3: "parity",
                5: "ready",
                25: "stable",
                28: "off",
            }.get(second, "free 5000")
            lines.append(f"S87H 2027-01-01T00:00:{second:02d}Z {step}")
        path.write_text("\n".join(lines))
        self.assertEqual(stages(path, "replacement")[1], 5000)
        for bad in (
            lines[:2] + lines[3:],
            lines[:6] + lines[21:],
            [line.replace("5000", "3110") for line in lines],
            lines + lines,
        ):
            path.write_text("\n".join(bad))
            with self.assertRaises(ValueError):
                stages(path, "replacement")

    def test_missing_corruption_control_and_changed_parity(self):
        new = self.a | {"mode": "replacement"}
        for name in ("rejected", "parity"):
            with self.log.open("w") as out, redirect_stdout(out):
                print("S84-boot\nS84-verified")
                if name != "rejected":
                    emit("rejected", "corrupt")
                emit("parity", "0" * 64 if name == "parity" else new["receipts"])
                emit("ready", new)
                emit("stable", 21)
                print("S84-complete")
            with self.assertRaises(ValueError):
                parse(self.log, "replacement", RUN)
