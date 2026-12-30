"""ADR 0054 checks for a dedicated disposable Linux amd64 guest."""

import concurrent.futures
import copy
import hashlib
import http.client
import json
import os
import secrets
import signal
import socket
import sqlite3
import struct
import subprocess
import sys
import time
import uuid
from pathlib import Path

BIN = Path("/opt/skifflet-v0160")
sys.path.insert(0, str(BIN))
import guest as g

PG, STOCK = (BIN / "refs").read_text().splitlines()

PUBLIC = "billing.yaml"

RUN = uuid.uuid4().hex[:10]


def compose(file, *args, outcome="ok"):
    return g.cli(
        "compose", "--env-file", "public.env", "-f", file, *args, outcome=outcome
    )


def change(file, op, key, outcome="ok"):
    return compose(file, op, "--request", RUN + key, outcome=outcome)


def read(file, command, *args):
    return json.loads(
        g.output(
            str(BIN / "skifflet"),
            "compose",
            "--env-file",
            "public.env",
            "-f",
            str(BIN / file),
            command,
            *args,
            "--json",
        )
    )


def submit(model, key, outcome, action="up"):
    # Exercise server validation without relying on CLI filtering.
    with socket.socket(socket.AF_UNIX) as peer:
        peer.settimeout(18)
        peer.connect(str(g.SOCK))

        def exchange(body):
            raw = json.dumps(body, separators=(",", ":")).encode()
            assert len(raw) <= 4096
            peer.sendall(struct.pack(">I", len(raw)) + raw)
            (size,) = struct.unpack(">I", peer.recv(4, socket.MSG_WAITALL))
            assert 0 < size <= 65536
            return json.loads(peer.recv(size, socket.MSG_WAITALL))

        session = exchange({"versions": [[0, 2]]})
        model = dict(model)
        model["_policy"] = (
            "0" * 64
            if key == "stale"
            else next(
                k.split(":")[1]
                for k in session["capabilities"]
                if k.startswith("compose-policy:")
            )
        )
        reply = exchange(
            {
                "version": session["version"],
                "operation": {
                    "op": "compose",
                    "project": model,
                    "action": {"command": action, "request": RUN + key},
                },
            }
        )
        assert reply["outcome"] == outcome, reply


def image_hashes():
    # Hash every regular file without following symlinks.
    root = g.STATE / "images"
    files = {
        str(p.relative_to(root)): hashlib.file_digest(
            p.open("rb"), "sha256"
        ).hexdigest()
        for p in root.rglob("*")
        if not p.is_symlink() and p.is_file()
    }
    assert len(files) > 100
    return files


def ledger():
    with sqlite3.connect(f"file:{g.STATE}/ledger.db?mode=ro", uri=True) as db:
        assert db.execute("pragma integrity_check").fetchone() == ("ok",)
        assert not db.execute(
            "select generation from oci_projects where phase!='down'"
        ).fetchall()
        assert not db.execute(
            "select request from compose_receipts where outcome='pending'"
        ).fetchall()
        rows = db.execute("select resolved,progress from attempts").fetchall()
        assert all(r and json.loads(p)["clean"] for r, p in rows)
        return len(rows)


def ps():
    return compose(PUBLIC, "ps")


def live(row, value):
    db = row["service"] == "db"
    token = row["invocation"]
    assert len(token) == 32 and token.isalnum()
    assert (
        row["phase"] == "running"
        and row["image"] == PG
        and row["published"] == (None if db else "127.0.0.1:18080")
    )
    pid = g.output(
        "systemctl",
        "show",
        "skifflet-" + token + ".service",
        "-p",
        "MainPID",
        "--value",
    )
    proc = Path("/proc") / pid
    for namespace in ("ipc", "mnt", "pid", "net"):
        assert (proc / "ns" / namespace).stat().st_ino != Path(
            "/proc/1/ns", namespace
        ).stat().st_ino
    for family in ("-4", "-6"):
        assert not g.output(
            "nsenter", "-n", "-t", pid, "ip", family, "route", "show", "default"
        )
    group = (
        Path("/sys/fs/cgroup/skifflet.slice") / f"skifflet-{token}.service" / "workload"
    )
    controls = {
        "cpu.max": "100000 100000" if db else "50000 100000",
        "memory.max": str((256 if db else 96) << 20),
        "pids.max": "64" if db else "16",
    }
    assert json.loads((g.STATE / token / "verified-limits").read_bytes()) == controls
    assert all((group / k).read_text().strip() == v for k, v in controls.items())
    tasks = (group / "cgroup.procs").read_text().split()
    assert pid in tasks and len(tasks) >= 2
    for task in tasks:
        try:
            task_dir = Path("/proc", task)
            status = (task_dir / "status").read_text()
            for attr in ("cmdline", "environ"):
                check(value, (task_dir / attr).read_bytes())
        except (FileNotFoundError, ProcessLookupError):
            assert task != pid
            continue
        fields = dict(line.split(":", 1) for line in status.splitlines())
        assert (
            fields["Uid"].split()
            == fields["Gid"].split()
            == (["70"] if db else ["65532"]) * 4
        )
        assert int(fields["CapEff"], 16) == 0 and fields["NoNewPrivs"].strip() == "1"
        assert fields["Seccomp"].strip() == "2"
    mounts = {
        f[4]: set(f[5].split(","))
        for f in (
            line.split() for line in (proc / "mountinfo").read_text().splitlines()
        )
    }
    for target in ["/data", "/run/secrets"] if db else ["/run/secrets"]:
        assert {
            "nodev",
            "noexec",
            "nosuid",
            "rw" if target == "/data" else "ro",
        } <= mounts[target]
    assert not g.output("ss", "-lntH", "sport = :5432")
    dest = proc / "root/run/secrets"
    only = "password" if db else "pgpass"
    assert [f.name for f in dest.iterdir()] == [only]
    assert (dest / only).stat().st_mode & 0o7777 == 0o400
    return proc


def volumes():
    return {v["name"]: v["id"] for v in g.cli("volume", "ls")["items"]}


CREDENTIALS = Path("/run/skifflet-v0160-credentials")


def check(value, data):
    if value in data:
        raise AssertionError("synthetic credential exposed")


def request(method, expected):
    conn = http.client.HTTPConnection("127.0.0.1", 18080, timeout=5)
    try:
        conn.request(method, "/invoices")
        reply = conn.getresponse()
        assert reply.status == 200
        assert json.loads(reply.read()) == {"site": "ledger-demo", "value": expected}
    finally:
        conn.close()


def preflight():
    config = read(PUBLIC, "config")
    plan = read(PUBLIC, "plan", "--local")
    assert plan["execution_supported"] and plan["start_order"] == ["db", "web"]
    assert config["services"]["web"]["environment"] == {"SITE_NAME": "ledger-demo"}
    for i, (role, key, value) in enumerate(
        [
            ("web", "user", "0:0"),
            ("db", "user", "unknown"),
            ("web", "secrets", ["password"]),
            ("db", "secrets", ["pgpass"]),
            ("web", "command", ["-ec", "cat /run/secrets/pgpass"]),
            ("db", "healthcheck", {"test": ["CMD", "/bin/sh"]}),
            ("web", "depends_on", {}),
            ("web", "environment", {"PGPASSWORD": "denied"}),
            ("db", "read_only", False),
        ]
    ):
        bad = copy.deepcopy(config)
        bad["services"][role][key] = value
        submit(bad, "bad" + str(i), "rejected")
    submit(config, "stale", "rejected")
    assert not volumes() and not ps()["items"]
    print("Nine invalid models, missing credentials and stale grant refused")


def health_failure(worker):
    # Freeze PID 2 only. Keep the namespace supervisor and its checks running.
    children = (worker / "task" / worker.name / "children").read_text().split()
    apps = [
        int(pid)
        for pid in children
        if Path("/proc", pid, "comm").read_text().strip() == "billing"
    ]
    assert len(apps) == 1
    fd = os.pidfd_open(apps[0])
    try:
        assert (
            str(apps[0])
            in (worker / "task" / worker.name / "children").read_text().split()
        )
        signal.pidfd_send_signal(fd, signal.SIGSTOP)
        try:
            g.until(lambda: ps()["items"][1]["health"] == "unhealthy")
        finally:
            signal.pidfd_send_signal(fd, signal.SIGCONT)
    finally:
        os.close(fd)
    g.until(lambda: ps()["items"][1]["health"] == "healthy")
    print("Two missed checks and recovery observed")


def exercise(value):
    before = image_hashes()
    first = None
    for i in range(2):
        key = "start" + str(i)
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(change, PUBLIC, "up", key)
            held = False
            while not future.done():
                rows = ps()["items"]
                if (
                    len(rows) == 2
                    and rows[0]["phase"] == "running"
                    and rows[0]["health"] != "healthy"
                    and rows[1]["phase"] == "held"
                ):
                    held = True
                time.sleep(0.05)
            receipt = future.result()
        if not i:
            assert held, "missing observed dependency gate"
            print("Web held while database was running without positive readiness")
        assert change(PUBLIC, "up", key) == receipt
        g.until(lambda: [r["health"] for r in ps()["items"]] == ["healthy", "healthy"])
        db, web = ps()["items"]
        print("Healthy pair", i + 1)
        for row in (db, web):
            proc = live(row, value)
            check(value, json.dumps(g.cli("inspect", row["invocation"])).encode())
        if not i:
            first = receipt
            ids = volumes()
            assert list(ids) == ["billing_database"]
            request("GET", 0)
            request("POST", 1)
            request("GET", 100)
            health_failure(proc)
            assert web["invocation"] == ps()["items"][1]["invocation"]
        else:
            assert receipt["generation"] != first["generation"] and ids == volumes()
            request("GET", 100)
            request("POST", 2)
            request("GET", 200)
        for cmd in ("ps", "logs"):
            check(value, json.dumps(compose(PUBLIC, cmd)).encode())
        change(PUBLIC, "down", "stop" + str(i))
        assert ids == volumes() and not ps()["items"]
        print("Generation", i + 1, "committed cents", 100 * (i + 1))
    assert before == image_hashes() and ledger() == 4
    vid = ids["billing_database"]
    assert (
        g.cli("volume", "inspect", "billing_database")["id"] == vid and len(vid) == 32
    )
    path = g.STATE / "volumes" / vid
    cluster = path / "pg"
    assert list(path.iterdir()) == [cluster] and not cluster.is_symlink()
    assert (
        cluster.stat().st_uid == 70 and (cluster / "PG_VERSION").read_bytes() == b"16\n"
    )
    assert not (cluster / "postmaster.pid").exists()
    evidence = g.STATE / ("evidence-" + RUN)
    evidence.mkdir(mode=0o700)
    cluster.rename(evidence / "pg")
    assert g.cli("volume", "rm", "billing_database", "--id", vid)["removed"]
    assert not volumes()
    g.cli("rmi", PG)
    other = "inventory.yaml"
    try:
        change(other, "up", "other")
        g.until(
            lambda: (
                [r["health"] for r in compose(other, "ps")["items"]]
                == ["healthy", "healthy"]
            )
        )
        conn = http.client.HTTPConnection("127.0.0.1", 18080, timeout=5)
        conn.request("GET", "/")
        assert conn.getresponse().read() == b"warehouse:42"
        conn.close()
        print(
            "Independent inventory returned warehouse:42 with image defaults and service files"
        )
    finally:
        if compose(other, "ps")["phase"] != "down":
            change(other, "down", "endother")
    g.cli("rmi", STOCK)


def main():
    assert g.BIN == BIN and sys.argv[1:] == []
    g.check_guest()
    g.idle()
    baseline = g.snapshot()
    start = int(time.time())
    value = secrets.token_hex(32).encode()
    files = {}
    g.start()
    try:
        for image in (PG, STOCK):
            result = g.cli("pull", image)
            assert result["digest"] == image.split("@")[1]
        print("Verified two local images without registry access")
        submit(read(PUBLIC, "config"), "absent", "rejected")
        CREDENTIALS.mkdir(mode=0o700)
        for name, uid, prefix in [
            ("password", 70, b""),
            ("pgpass", 65532, b"db:5432:postgres:postgres:"),
        ]:
            parent = CREDENTIALS / (name + "-one")
            parent.mkdir(mode=0o700)
            path = parent / name
            with path.open("xb") as stream:
                stream.write(prefix + value + b"\n")
            files[path] = path.stat().st_ino
            os.chown(path, uid, uid)
            path.chmod(0o400)
            parent.chmod(0o555)
        link = path.with_name("unexpected")
        link.symlink_to(path.name)
        try:
            submit(read(PUBLIC, "config"), "extra", "rejected")
        finally:
            link.unlink()
        path.chmod(0o440)
        submit(read(PUBLIC, "config"), "unsafe", "rejected")
        assert not volumes()
        path.chmod(0o400)
        for surface in [read(PUBLIC, "config"), read(PUBLIC, "plan", "--local")]:
            check(value, json.dumps(surface).encode())
        preflight()
        exercise(value)
    finally:
        try:
            if ps()["phase"] != "down":
                change(PUBLIC, "down", "cleanup")
        finally:
            g.stop()
            for path, inode in files.items():
                assert path.lstat().st_ino == inode
                path.unlink()
                path.parent.rmdir()
            if files:
                CREDENTIALS.rmdir()
    g.check_guest()
    g.idle()
    assert g.snapshot() == baseline and ledger() == 6 and not CREDENTIALS.exists()
    for path in g.STATE.glob("ledger.db*"):
        check(value, path.read_bytes())
    check(
        value,
        subprocess.check_output(
            [
                "journalctl",
                "--since",
                f"@{start}",
                "-u",
                "skifflet*.service",
                "--no-pager",
            ]
        ),
    )
    assert not list(g.STATE.glob("*/bundle/rootfs")) and not list(
        (g.STATE / "images").iterdir()
    )
    print(
        "Clean ledger, six attempts, unchanged network and no synthetic password in audited surfaces"
    )


if __name__ == "__main__":
    main()
