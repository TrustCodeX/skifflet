"""Operator in a disposable, offline guest. Never install in a customer image."""

import hashlib
import http.client
import json
import os
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path("/trial")
N = 32


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def check_disk(binding, vm, disk):
    require(vm and disk and binding["peer"], "empty identity")
    require(vm == binding["vm"] and disk == binding["fs"], "assignment mismatch")
    require(binding["peer"] != disk, "duplicate filesystem")


def readback(db, key):
    require(db.execute("PRAGMA integrity_check").fetchall() == [("ok",)], "SQLite")
    require(not db.execute("PRAGMA foreign_key_check").fetchall(), "foreign key")
    rows = db.execute("SELECT id,scope,body FROM records ORDER BY id").fetchall()
    require(len(rows) == N, "missing, extra or uncommitted rows")
    require(
        all(n == i and owner == key for i, (n, owner, _) in enumerate(rows)), "scope"
    )
    return digest(json.dumps(rows).encode())


def seed(path, key):
    require(not path.exists(), "existing fixture")
    db = sqlite3.connect(path)
    require(db.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",), "WAL")
    db.execute("PRAGMA synchronous=FULL")
    db.execute("PRAGMA wal_autocheckpoint=0")
    db.execute("CREATE TABLE records(id INTEGER PRIMARY KEY,scope TEXT,body TEXT)")
    for i in range(N):
        with db:
            db.execute(
                "INSERT INTO records VALUES (?,?,?)", (i, key, os.urandom(32).hex())
            )
    expected = readback(db, key)
    fd = os.open(path.parent, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
    return db, expected


def emit(event, **data):
    print(
        "S85", json.dumps(dict(event=event, **data), separators=(",", ":")), flush=True
    )


def validate(g, binding):
    vm = Path("/sys/class/dmi/id/product_uuid").read_text().strip()
    disk = g.run("blkid", "-s", "UUID", "-o", "value", "/dev/sda")
    check_disk(binding, vm, disk)
    # The wrong identity must fail the very same admission used for the real mount.
    for wrong in (
        dict(binding, fs=binding["peer"], peer=disk),
        dict(binding, vm="wrong"),
    ):
        try:
            check_disk(wrong, vm, disk)
        except RuntimeError:
            continue
        raise RuntimeError("foreign association admitted")
    require(
        g.run("lsblk", "-dnro", "NAME", "--include", "8") == "sda", "unexpected disk"
    )
    require(
        g.run("blkid", "-s", "TYPE", "-o", "value", "/dev/sda") == "ext4", "filesystem"
    )
    require(not os.path.ismount(ROOT), "already mounted")
    ROOT.mkdir(mode=0o700)
    g.run("mount", "-o", "nodev,nosuid", "/dev/sda", ROOT)
    require(
        os.path.ismount(ROOT)
        and g.run("findmnt", "-nro", "UUID", "--mountpoint", ROOT) == disk,
        "mount identity",
    )
    require(os.stat(ROOT).st_dev == os.stat("/dev/sda").st_rdev, "device")
    require(os.statvfs(ROOT).f_bavail * os.statvfs(ROOT).f_frsize > 1 << 30, "reserve")


def inventory(g, side):
    ref = json.loads(Path("static/hub.json").read_bytes())["hosted_site"]["image"]
    images = g.cli("images")["items"]
    require(
        len(images) == 1 and images[0]["digest"] == ref.split("@")[1],
        "inventory mismatch",
    )
    project = g.cli("compose", "-f", "static/site.yaml", "ps")
    require(
        project["project"] == "sample" + side and len(project["items"]) == 1, "project"
    )
    require(project["generation"] and project["revision"], "project identity")
    engine = (g.STATE / "identity").read_bytes()
    identity = digest(
        engine + json.dumps([project["generation"], project["revision"], ref]).encode()
    )
    return identity, project["phase"]


def launch(g, path, restore):
    state = path / "engine"
    if restore:
        require(
            all((state / f).is_file() for f in ("identity", "ledger.db")),
            "missing installation",
        )
    else:
        state.mkdir(mode=0o700)
    require(
        not state.is_symlink() and state.stat().st_dev == ROOT.stat().st_dev,
        "state location",
    )
    g.run("mount", "--bind", state, g.STATE)
    require(os.path.ismount(g.STATE) and os.path.samefile(state, g.STATE), "wrong bind")
    g.run("install", "-m0444", "static/hub.json", g.BASE / "hub.json")
    # No offline blobs are staged in the controller installation on recovery.
    if not restore:
        dest = g.BASE / "blobs"
        dest.mkdir()
        dest.chmod(0o755)
        for blob in Path("static/blobs").iterdir():
            g.run("install", "-m0444", blob, dest / blob.name)
    g.run("systemctl", "start", g.UNIT)
    for _ in range(100):
        if Path("/run/skifflet-v0380/api.sock").is_socket():
            break
        time.sleep(0.15)
    if not restore:
        require(not g.cli("images")["items"], "nonempty ledger")
        g.cli(
            "pull",
            json.loads(Path("static/hub.json").read_bytes())["hosted_site"]["image"],
        )
        g.change("static", "up")


def site(g, side):
    try:
        return g.get() == side + "-static"
    except OSError:
        return False


def check_view(g, identity, data, side):
    # Inspect from the operator side instead of adding a reader to the static image.
    proc = Path("/proc") / identity[2]
    mountinfo = (proc / "mountinfo").read_text().splitlines()
    require(
        any(
            line.split()[4] == "/" and "ro" in line.split()[5].split(",")
            for line in mountinfo
        ),
        "site root writable",
    )
    for hidden in (data, g.STATE / "ledger.db"):
        target = proc / "root" / hidden.relative_to("/")
        require(hidden.is_file() and not target.exists(), "operator data exposed")
    require((proc / "root/own").read_text() == side + "-static", "site view control")


def ownership(identity):
    return {
        "invocation": digest(str(identity[0]).encode()),
        "instance": digest(identity[1].encode()),
    }


def wait_ready(g, side, data, common, started):
    while time.monotonic() - started < 30:
        try:
            if (
                inventory(g, side)[1] == "running"
                and g.get(timeout=1) == side + "-static"
            ):
                live = g.snapshot(side, "static")
                check_view(g, live, data, side)
                delay = time.monotonic() - started
                require(delay < 30, "startup deadline exceeded")
                emit("ready", delay=delay, **ownership(live), **common)
                return live
        except (OSError, http.client.HTTPException):
            pass
        time.sleep(0.15)
    emit("unavailable", **common)
    return None


def trial(g):
    cfg = json.loads(Path("assignment.json").read_text())
    side = cfg["side"]
    name = cfg["run"]
    mode = Path("mode").read_text().strip()
    require(
        mode in ("witness", "cut", "return") and name.isalnum() and side in ("a", "b"),
        "scope",
    )
    validate(g, cfg)
    key = digest(json.dumps(cfg, sort_keys=True).encode())
    boot = digest(Path("/proc/sys/kernel/random/boot_id").read_bytes())
    path = ROOT / ("power-" + name + "-" + side)
    require(
        not (ROOT / ("power-" + name + "-" + ("b" if side == "a" else "a"))).exists(),
        "foreign marker",
    )
    restore = mode == "return"
    if not restore:
        path.mkdir(mode=0o700)
    require(
        path.is_dir()
        and not path.is_symlink()
        and path.stat().st_dev == ROOT.stat().st_dev,
        "state directory",
    )
    data = path / "operator.db"
    common = {"side": side, "trial": name, "binding": key, "boot": boot, "mode": mode}
    emit("verified", **common)
    if restore:
        db = sqlite3.connect(f"file:{data}?mode=rw", uri=True)
        ack = readback(db, key)
        emit("readback", records=N, ack=ack, **common)
    opt_in = "SKIFFLET_HOSTED_BOOT=" in Path("controller.service").read_text()
    started = time.monotonic()
    launch(g, path, restore)
    if not restore:
        for _ in range(50):
            if site(g, side):
                break
            time.sleep(0.2)
        identity = g.snapshot(side, "static")
    engine, phase = inventory(g, side)
    if restore:
        live = wait_ready(g, side, data, common, started) if opt_in else None
        begin = time.monotonic()
        hits = 0
        for i in range(41):
            time.sleep(max(0, begin + i - time.monotonic()))
            require(time.monotonic() - begin - i < 1, "missed target sample")
            hits += int(site(g, side))
        final, last_phase = inventory(g, side)
        require(final == engine and ack == readback(db, key), "unstable return")
        if live:
            require(g.snapshot(side, "static") == live, "replacement drift")
        emit(
            "return",
            engine=engine,
            initial=phase,
            phase=last_phase,
            hits=hits,
            elapsed=time.monotonic() - begin,
            **common,
        )
        if live:
            g.stop("static")
        return
    require(phase == "running" and site(g, side), "initial site")
    db, ack = seed(data, key)
    check_view(g, identity, data, side)
    emit("ack", records=N, ack=ack, engine=engine, **ownership(identity), **common)
    if mode == "cut":
        db.execute("INSERT INTO records VALUES (?,?,?)", (N, key, "pending"))
        require(db.in_transaction and site(g, side), "cut readiness")
        emit("armed", **common)
        time.sleep(55)
        raise RuntimeError("power cut missed")
    begin = time.monotonic()
    for i in range(181):
        time.sleep(max(0, begin + i - time.monotonic()))
        sent = time.monotonic()
        require(sent - begin - i < 1 and site(g, side), "neighbor failure")
        elapsed = time.monotonic() - sent
        require(elapsed < 5, "neighbor latency")
        emit("probe", i=i, ms=round(1000 * elapsed, 3))
    require(
        identity == g.snapshot(side, "static")
        and inventory(g, side) == (engine, phase),
        "neighbor replacement",
    )
    require(readback(db, key) == ack, "neighbor records")
    emit("observed", **common, ack=ack, engine=engine, elapsed=time.monotonic() - begin)
    g.stop("static")


if __name__ == "__main__":
    # Use only the hash-checked, read-only trial payload.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import guest

    try:
        trial(guest)
    except Exception:
        print("S85-ABORT", flush=True)
        raise
