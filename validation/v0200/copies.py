"""Exercise version checks and manual boot review on private ledger copies only."""

import hashlib
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))
import guest as g


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def receipts(path):
    with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as db:
        assert db.execute("pragma integrity_check").fetchone() == ("ok",)
        return list(db.execute("select * from compose_receipts order by rowid"))


def exercise():
    g.check_guest()
    assert not g.output("systemctl", "list-units", "--no-legend", g.UNIT)
    ledger = g.STATE / "ledger.db"
    saved = g.STATE / "ledger.v1.backup"
    assert not saved.exists() and not list(g.STATE.glob("ledger.db-*"))
    assert ledger.is_file() and not ledger.is_symlink()
    original = digest(ledger)
    history = receipts(ledger)
    assert history and all(r[4] != "pending" for r in history)
    with sqlite3.connect(f"file:{ledger}?mode=ro", uri=True) as db:
        assert db.execute("pragma user_version").fetchone() == (2,)
        assert not db.execute(
            "select 1 from oci_projects where phase!='down'"
        ).fetchall()
    folder = Path(tempfile.mkdtemp(prefix="copies-", dir=g.STATE))
    parked = folder / "original.db"
    os.rename(ledger, parked)
    try:
        shutil.copyfile(parked, ledger)
        ledger.chmod(0o600)
        with sqlite3.connect(ledger) as db:
            db.executescript(
                "DROP TABLE recovery_review; DROP TABLE controller_boot; PRAGMA user_version=1;"
            )
        one = digest(ledger)
        command = [g.BIN / "skifflet-engine", "migrate"]
        subprocess.run(command, check=True, timeout=15)
        assert saved.is_file() and digest(saved) == one
        restored = folder / "restored.db"
        shutil.copyfile(saved, restored)
        assert digest(restored) == one and receipts(restored) == history == receipts(
            ledger
        )
        print(
            "Migrated a version-one copy, restored the backup byte for byte, matched",
            len(history),
            "receipts.",
        )
        g.start()
        g.stop()
        with sqlite3.connect(ledger) as db:
            db.execute("update controller_boot set boot='simulated-prior-boot'")
            db.execute(
                "update oci_projects set phase='stopped' where rowid in (select max(rowid) from oci_projects group by project)"
            )
            db.execute(
                "update oci_projects set phase='updating' where rowid=(select max(rowid) from oci_projects)"
            )
            count = db.execute("select count(*) from attempts").fetchone()
            manual = db.execute(
                "select generation from oci_projects where phase='stopped'"
            ).fetchall()
            affected = db.execute(
                "select project from oci_projects where phase='updating'"
            ).fetchone()
        g.start()
        try:
            if affected == ("shop",):
                assert manual
                reply = g.cli("compose", "-f", "next.yaml", "ps")
                assert reply["phase"] == "recovery"
                assert all(
                    row["health"] != "healthy"
                    and not row["published"]
                    and not row["bindings"]
                    and row["live_instance"] is None
                    for row in reply["items"]
                )
                g.cli(
                    "compose",
                    "-f",
                    "next.yaml",
                    "up",
                    "--request",
                    "unsafe-retry",
                    outcome="conflict",
                )
                assert (
                    g.cli(
                        "compose", "--env-file", "public.env", "-f", "other.yaml", "ps"
                    )["phase"]
                    == "stopped"
                )
        finally:
            g.stop()
        with sqlite3.connect(f"file:{ledger}?mode=ro", uri=True) as db:
            assert db.execute("select count(*) from attempts").fetchone() == count
            assert (
                db.execute(
                    "select generation from oci_projects where phase='stopped'"
                ).fetchall()
                == manual
            )
            assert db.execute(
                "select count(*) from recovery_review where prior_phase='updating'"
            ).fetchone() == (1,)
            assert db.execute(
                "select count(*) from oci_projects where phase='recovery' and deadline=0"
            ).fetchone() == (1,)
            assert not db.execute(
                "select * from oci_projects where phase not in ('down','stopped','recovery')"
            ).fetchall()
        assert receipts(ledger) == history
        print(
            "Simulated a boot change on the copy. No invocation added or receipt rewritten."
        )
        with sqlite3.connect(ledger) as db:
            db.execute("pragma user_version=999")
        future = digest(ledger)
        assert (
            subprocess.run(
                command, check=False, capture_output=True, timeout=15
            ).returncode
            != 0
        )
        assert future == digest(ledger)
        print("Unsupported schema refused without writes.")
    finally:
        assert not g.SOCK.exists() and not g.output(
            "systemctl", "list-units", "--no-legend", g.UNIT
        )
        assert not list(g.STATE.glob("ledger.db-*"))
        if ledger.exists():
            ledger.rename(folder / "migration-test.db")
        if saved.exists():
            saved.rename(folder / "ledger.v1.backup")
        assert digest(parked) == original
        parked.rename(ledger)
    assert digest(ledger) == original and receipts(ledger) == history
    print("Original ledger unchanged.")


if __name__ == "__main__":
    exercise()
