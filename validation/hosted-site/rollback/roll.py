"""Synthetic, offline guest fixture for ADR 0088. Run from a verified payload."""

import hashlib
import json
import os
import sqlite3
import sys
import time
from contextlib import closing
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

if not Path(__file__).with_name("rebuild.py").is_file():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "rebuild"))

from rebuild import (
    TOTAL,
    database,
    deployment,
    digest,
    encode,
    read,
    receipt,
    require,
    token,
    verify,
    write,
)

OLD = "51d91c5be65bb61b79e96b7d1d6aaf5928c2b15d01006c2656b809196087d536"
NEW = "3b03ecb488f4765ee068a3369922a8bde4e39da1aa0bb10583f7f21d9dbb4ad7"
PLAN = (("a", 14, OLD), ("b", 15, OLD), ("b", 15, NEW), ("b", 15, OLD), ("a", 14, OLD))


def validate(run, rows, acks, count):
    require(token(run) and len(rows) == count and len(acks) == count, "missing history")
    for i, row in enumerate(rows):
        require(type(row) is list and len(row) == 5, "row")
        n, scope, key, body, event = row
        require(type(n) is int and n == i and scope == run, "sequence or scope")
        require(token(key) and token(body, 64) and token(event), "record")
    for k in (2, 4):
        require(len({r[k] for r in rows}) == count, "duplicate")
    require(encode([receipt(r) for r in rows]) == encode(acks), "receipts")


def emit(kind, value):
    print("S88", kind, encode(value).decode(), flush=True)


def os_check(g, version):
    require(
        f"TrustCode OS 0.{version}.0 " in Path("/etc/os-release").read_text(),
        "wrong live root",
    )
    caps = json.loads(g.run("tc-node", "capabilities"))
    require(
        caps["ok"] and caps["read_only"] and caps["kind"] == "capabilities",
        "node tools",
    )
    available = Path("/usr/bin/tc-recover").is_file()
    require(available == (version == 15), "host capability")
    if available:
        status = json.loads(g.run("tc-recover", "status"))
        require(
            status == {"armed": False, "blocked": False, "configured": False},
            "recovery armed",
        )
    return available


def executable(g):
    pid = int(g.run("systemctl", "show", "-p", "MainPID", "--value", g.UNIT))
    require(pid > 1, "controller")
    exe = Path("/proc") / str(pid) / "exe"
    require(exe.samefile(g.BASE / "skifflet-engine"), "process path")
    return hashlib.sha256(exe.read_bytes()).hexdigest()


def trial(g):
    step = int(Path("step").read_text())
    require(0 <= step < len(PLAN), "step")
    _, version, binary = PLAN[step]
    capable = os_check(g, version)
    run = Path("run").read_text().strip()
    rows, acks = [
        json.loads(Path(name).read_bytes()) for name in ("rows.json", "acks.json")
    ]
    validate(run, rows, acks, TOTAL + step)
    root = Path("/trial")
    require(root.is_mount(), "dedicated disk")
    directory = root / ("r88-" + os.urandom(16).hex())
    directory.mkdir(mode=0o700)
    path = directory / "data.db"
    with closing(database(path)) as db:
        for row in rows:
            write(db, row)
    verify(path, acks)
    g.start("a", "static")
    require(executable(g) == binary, "wrong running engine")
    live = g.snapshot("a", "static")
    info = deployment(g)
    info.update(
        step=step,
        run=run,
        binary=binary,
        os=version,
        kernel=os.uname().release,
        recover=capable,
        prior=digest(acks),
        instance=digest(live[1]),
        vm=digest(Path("/sys/class/dmi/id/product_uuid").read_text().strip().lower()),
        disk=digest(g.run("findmnt", "-nro", "UUID", "--mountpoint", root)),
        boot=digest(Path("/proc/sys/kernel/random/boot_id").read_text()),
    )
    require(g.get() == "a-static", "site readiness")
    emit("ready", info)
    new = [
        len(rows),
        run,
        os.urandom(16).hex(),
        os.urandom(32).hex(),
        os.urandom(16).hex(),
    ]
    with closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA synchronous=FULL")
        write(db, new)
    acks.append(receipt(new))
    emit("ack", acks[-1])
    verify(path, acks)
    start = time.monotonic()
    for n in range(21):
        time.sleep(max(0, start + n - time.monotonic()))
        require(
            g.get(timeout=1) == "a-static" and time.monotonic() - start - n < 1, "probe"
        )
    require(
        live == g.snapshot("a", "static") and executable(g) == binary, "owner drift"
    )
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        exported = read(db)
    validate(run, exported, acks, TOTAL + step + 1)
    for record in exported:
        emit("row", record)
    emit("stable", {"count": len(exported), "probes": 21, "receipts": digest(acks)})
    g.stop("static")
    g.run("umount", root)


if __name__ == "__main__":
    import guest

    trial(guest)
