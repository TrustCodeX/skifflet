"""Offline, synthetic logical backup trial. No SQL or paths come from a backup."""

import hashlib
import json
import os
import re
import sqlite3
import sys
import time
from contextlib import closing
from pathlib import Path

BASE, TOTAL = 32, 40
ROOT = Path("/trial")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def encode(value):
    return json.dumps(value, separators=(",", ":"), allow_nan=False).encode()


def digest(value):
    return hashlib.sha256(encode(value)).hexdigest()


def emit(kind, value):
    print("S87", kind, encode(value).decode(), flush=True)


def token(value, length=32):
    return isinstance(value, str) and re.fullmatch(f"[0-9a-f]{{{length}}}", value)


def receipt(row):
    return [*row[:3], digest(row[3]), row[4]]


def validate(run, base, tail, witness):
    require(token(run), "run")
    for part, offset, size in ((base, 0, BASE), (tail, BASE, TOTAL - BASE)):
        require(type(part) is list and len(part) == size, "incomplete export")
        for n, row in enumerate(part, offset):
            require(type(row) is list and len(row) == 5, "shape")
            i, scope, key, body, event = row
            require(type(i) is int and i == n and scope == run, "order or scope")
            require(token(key) and token(body, 64) and token(event), "format")
    rows = base + tail
    for i in (2, 4):
        require(len({r[i] for r in rows}) == TOTAL, "duplicate identity")
    require(encode([receipt(r) for r in rows]) == encode(witness), "receipt mismatch")


def database(path):
    path.touch(mode=0o600, exist_ok=False)
    db = sqlite3.connect(path)
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA synchronous=FULL")
    db.executescript("""
        CREATE TABLE orders(seq INTEGER PRIMARY KEY, scope TEXT NOT NULL,
            receipt TEXT UNIQUE NOT NULL, body TEXT NOT NULL);
        CREATE TABLE outbox(receipt TEXT PRIMARY KEY REFERENCES orders(receipt),
            event TEXT UNIQUE NOT NULL);
    """)
    return db


def write(db, row):
    with db:
        db.execute("INSERT INTO orders VALUES(?,?,?,?)", row[:4])
        db.execute("INSERT INTO outbox VALUES(?,?)", (row[2], row[4]))


def read(db):
    with db:
        db.execute("BEGIN")
        require(
            db.execute("PRAGMA integrity_check").fetchall() == [("ok",)], "integrity"
        )
        require(not db.execute("PRAGMA foreign_key_check").fetchall(), "reference")
        rows = [
            list(r)
            for r in db.execute(
                "SELECT seq,scope,receipt,body,event FROM orders JOIN outbox USING(receipt) ORDER BY seq"
            )
        ]
        for table in ("orders", "outbox"):
            require(
                db.execute(f"SELECT count(*) FROM {table}").fetchone() == (len(rows),),
                "unpaired",
            )
    return rows


def export(path, run):
    witness = []
    with closing(database(path)) as db:
        for i in range(TOTAL):
            row = [
                i,
                run,
                os.urandom(16).hex(),
                os.urandom(32).hex(),
                os.urandom(16).hex(),
            ]
            write(db, row)
            witness.append(receipt(row))
            emit("ack", witness[-1])
            if i + 1 == BASE:
                base = read(db)
                for record in base:
                    emit("base", record)
        tail = read(db)[BASE:]
        for record in tail:
            emit("tail", record)
    validate(run, base, tail, witness)
    return witness


def verify(path, witness):
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        require([receipt(r) for r in read(db)] == witness, "readback")


def restore(path, run, base, tail, witness):
    validate(run, base, tail, witness)
    with closing(database(path)) as db:
        for row in base:
            write(db, row)
        require(read(db) == base, "checkpoint")
        for row in tail:
            write(db, row)
    verify(path, witness)


def recover(directory, path, run):
    base, tail, witness = [
        json.loads((directory / name).read_bytes())
        for name in ("base.json", "tail.json", "witness.json")
    ]
    damaged = json.loads(encode(base))
    damaged[0][3] = ("0" if base[0][3][0] != "0" else "1") + base[0][3][1:]
    try:
        restore(path, run, damaged, tail, witness)
    except ValueError as error:
        require(
            str(error) == "receipt mismatch" and not path.exists(), "unsafe admission"
        )
    else:
        raise RuntimeError("corrupt backup accepted")
    emit("rejected", "corrupt")
    restore(path, run, base, tail, witness)
    emit("parity", digest(witness))
    return witness


def deployment(g):
    project = g.cli("compose", "-f", "static/site.yaml", "ps")
    require(
        project["phase"] == "running" and project["revision"] and project["generation"],
        "phase",
    )
    return {
        "engine": digest((g.STATE / "identity").read_text()),
        "generation": digest(project["generation"]),
        "revision": digest(project["revision"]),
        "image": digest(
            json.loads(Path("static/hub.json").read_bytes())["hosted_site"]["image"]
        ),
    }


def trial(g):
    run = Path("run").read_text().strip()
    require(token(run) and os.path.ismount(ROOT), "unbound run")
    folder = ROOT / run
    folder.mkdir(mode=0o700)
    data = folder / "orders.db"
    mode = Path("mode").read_text().strip()
    require(mode in ("source", "replacement"), "mode")
    if mode == "replacement":
        witness = recover(Path("."), data, run)
    g.start("a", "static")
    identity = g.snapshot("a", "static")
    info = deployment(g)
    if mode == "source":
        witness = export(data, run)
    verify(data, witness)
    root = Path("/proc") / identity[2] / "root"
    require((root / "own").read_text() == "a-static", "root")
    for hidden in (data, g.STATE / "ledger.db"):
        require(
            hidden.is_file() and not (root / hidden.relative_to("/")).exists(),
            "visibility",
        )
    info.update(
        mode=mode,
        run=run,
        receipts=digest(witness),
        instance=digest(identity[1]),
        vm=digest(Path("/sys/class/dmi/id/product_uuid").read_text().strip().lower()),
        disk=digest(g.run("findmnt", "-nro", "UUID", "--mountpoint", ROOT)),
        boot=digest(Path("/proc/sys/kernel/random/boot_id").read_text()),
    )
    require(g.get() == "a-static", "readiness")
    emit("ready", info)
    start = time.monotonic()
    for n in range(21):
        time.sleep(max(0, start + n - time.monotonic()))
        require(
            g.get(timeout=1) == "a-static" and time.monotonic() - start - n < 1, "probe"
        )
    require(identity == g.snapshot("a", "static"), "replacement")
    verify(data, witness)
    emit("stable", 21)
    g.stop("static")
    g.run("umount", ROOT)


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import guest

    trial(guest)
