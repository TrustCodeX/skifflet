"""Local rejection tests. These do not simulate a successful guest trial."""

import sqlite3
import subprocess
import sys
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

from audit import audit, events, observer, recovered
from trial import N, check_disk, readback


def transcript():
    def event(side, mode, kind, **details):
        return {
            "side": side,
            "mode": mode,
            "event": kind,
            "binding": side * 64,
            "boot": {"cut": "1", "return": "2", "witness": "3"}[mode] * 64,
            "trial": "demo",
            **details,
        }

    cut = [
        event("a", "cut", "verified"),
        event("a", "cut", "ack", engine="c" * 64, ack="e" * 64, records=N),
        event("a", "cut", "armed"),
    ]
    returned = [
        event("a", "return", "verified"),
        event("a", "return", "readback", ack="e" * 64, records=N),
        event(
            "a",
            "return",
            "return",
            engine="c" * 64,
            phase="recovery",
            hits=0,
            elapsed=40.1,
        ),
    ]
    neighbor = [
        event("b", "witness", "verified"),
        event("b", "witness", "ack", engine="d" * 64, ack="f" * 64, records=N),
        *({"event": "probe", "i": i, "ms": 0.9} for i in range(181)),
        event("b", "witness", "observed", engine="d" * 64, ack="f" * 64, elapsed=180.1),
    ]
    return cut, returned, neighbor, cut[1].copy()


class Measurement(unittest.TestCase):
    def test_wrong_assignment(self):
        cfg = {"fs": "one", "vm": "first", "peer": "two"}
        check_disk(cfg, "first", "one")
        for vm, disk in [("second", "one"), ("first", "two"), ("first", "")]:
            with self.assertRaises(RuntimeError):
                check_disk(cfg, vm, disk)
        with self.assertRaises(RuntimeError):
            check_disk(dict(cfg, peer="one"), "first", "one")

    def test_local_writer_exit_before_commit(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "data.db"
            program = """
import os,sys
from pathlib import Path
from trial import seed,N
db,ack=seed(Path(sys.argv[1]),"a")
print(ack,flush=True)
db.execute("INSERT INTO records VALUES (?,?,?)",(N,"a","pending"))
os._exit(0)
"""
            ack = subprocess.check_output(
                [sys.executable, "-B", "-c", program, str(path)],
                cwd=Path(__file__).parent,
                text=True,
            ).strip()
            db = sqlite3.connect(path)
            try:
                self.assertEqual(readback(db, "a"), ack)
                with self.assertRaises(RuntimeError):
                    readback(db, "b")
                db.execute("UPDATE records SET body='changed' WHERE id=0")
                self.assertNotEqual(readback(db, "a"), ack)
                db.execute("DELETE FROM records WHERE id=0")
                with self.assertRaises(RuntimeError):
                    readback(db, "a")
            finally:
                db.close()

    def test_review_is_not_readiness(self):
        rows = transcript()
        self.assertFalse(audit(*rows)["automatic_site"])
        rows[1][-1]["phase"] = "running"
        self.assertFalse(audit(*rows)["automatic_site"])
        rows[1][-1]["hits"] = 41
        self.assertTrue(audit(*rows)["automatic_site"])

    def test_replacement_needs_two_new_identifiers_and_readiness(self):
        rows = transcript()
        cut, returned, neighbor, receipt = rows
        for r in (cut[1], receipt):
            r.update(invocation="1" * 64, instance="2" * 64)
        neighbor[1].update(invocation="3" * 64, instance="4" * 64)
        returned[-1].update(phase="running", hits=41)
        ready = dict(
            returned[0], event="ready", invocation="5" * 64, instance="6" * 64, delay=1
        )
        with self.assertRaises(RuntimeError):
            audit(*rows)
        returned.insert(2, ready)
        self.assertTrue(audit(*rows)["verified_replacement"])
        self.assertTrue(audit(*rows)["automatic_site"])
        for change in (
            {"instance": cut[1]["instance"]},
            {"invocation": neighbor[1]["invocation"]},
            {"delay": 30},
        ):
            returned[2] = ready | change
            with self.assertRaises(RuntimeError):
                audit(*rows)
        returned[2] = dict(returned[0], event="unavailable")
        self.assertFalse(audit(*rows)["automatic_site"])

    def test_pair_requires_two_verified_replacements(self):
        legacy = {"side": "a", "automatic_site": True, "verified_replacement": False}
        first = dict(legacy, verified_replacement=True)
        second = dict(first, side="b")
        self.assertTrue(recovered([first, second]))
        self.assertFalse(recovered([legacy, second]))
        self.assertFalse(recovered([first, first]))
        self.assertFalse(recovered([first, dict(second, automatic_site=False)]))

    def test_tamper(self):
        for group, index, key, value in [
            (1, 1, "ack", "0" * 64),
            (1, 1, "records", 31),
            (1, 2, "engine", "d" * 64),
            (2, -1, "engine", "c" * 64),
            (2, 4, "i", 3),
            (2, 5, "ms", 5000),
            (2, 3, "ms", float("nan")),
            (1, 2, "phase", "unknown"),
            (1, 1, "binding", "b" * 64),
            (0, 2, "mode", "other"),
        ]:
            rows = transcript()
            rows[group][index][key] = value
            with self.assertRaises(RuntimeError):
                audit(*rows)
        rows = transcript()
        for event in rows[1]:
            event["boot"] = rows[0][0]["boot"]
        with self.assertRaises(RuntimeError):
            audit(*rows)
        rows = transcript()
        rows[-1]["ack"] = "0" * 64
        with self.assertRaises(RuntimeError):
            audit(*rows)

    def test_boot_messages(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "witness.log"
            lines = "+ trap 'echo S84-fail-$LINENO' ERR\nS84-verified\nS84-complete\n"
            path.write_text(lines)
            self.assertEqual(events(path), [])
            for error in ("S84-fail-12", "S84-start-error-5", "S85-ABORT"):
                path.write_text(lines + error + "\n")
                with self.assertRaises(RuntimeError):
                    events(path)

    def test_supervision(self):
        start = datetime(2027, 1, 1, tzinfo=UTC)
        stages = {
            1: "watch b",
            21: "cut a",
            22: "off a",
            24: "start a",
            45: "data a",
            90: "result a",
            181: "observed b",
            185: "finished",
        }
        lines = [
            (start + timedelta(seconds=n)).isoformat()
            + " "
            + stages.get(n, "free 6000")
            for n in range(186)
        ]
        self.assertEqual(observer(lines, "a")["cut_to_readback_s"], 24)
        for bad in (
            lines[:22] + lines[23:],
            lines[:50] + lines[70:],
            lines[:-1],
            [x.replace("free 6000", "free 3199") for x in lines],
        ):
            with self.assertRaises(RuntimeError):
                observer(bad, "a")
