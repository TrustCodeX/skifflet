"""ADR 0052 checks for a dedicated disposable Linux amd64 guest."""

import copy
import hashlib
import json
import socket
import sqlite3
import struct
import subprocess
import sys
import uuid
from pathlib import Path

BIN = Path("/opt/skifflet-v0140")
sys.path.insert(0, str(BIN))
import guest as g
from import_image import PG

PUBLIC = "compose.yaml"
SOURCE = Path("/srv/skifflet-v0140/input/billing.sql")
RUN = uuid.uuid4().hex[:10]


def compose(file, *args, outcome="ok"):
    return g.cli("compose", "-f", file, *args, outcome=outcome)


def change(file, op, key, outcome="ok"):
    return compose(file, op, "--request", RUN + key, outcome=outcome)


def read(file, command, *args):
    return json.loads(
        g.output(
            str(BIN / "skifflet"),
            "compose",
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


def preflight():
    model = read(PUBLIC, "config")
    plan = read(PUBLIC, "plan", "--local")
    assert plan["execution_supported"] and plan["start_order"] == ["db", "billing"]
    assert len(plan["volumes"]) == 2 and plan["runtime_policy"]["requires_mount_grant"]
    for field, value in [
        ("source", "/etc"),
        ("source", "/srv/skifflet-v0140/input/../input"),
        ("read_only", False),
        ("bind", {"create_host_path": True}),
        ("target", "/data/sub"),
    ]:
        bad = copy.deepcopy(model)
        bad["services"]["billing"]["volumes"][0][field] = value
        submit(bad, "bind", "rejected")
    for field, value in [
        ("target", "/data"),
        ("target", "/data/reports"),
        ("source", "database"),
    ]:
        bad = copy.deepcopy(model)
        bad["services"]["db"]["volumes"][1][field] = value
        submit(bad, "volume", "rejected")
    for field, value in [("user", "0:0"), ("entrypoint", ["/bin/bash"])]:
        bad = copy.deepcopy(model)
        bad["services"]["db"][field] = value
        submit(bad, "process", "rejected")
    assert not g.cli("ps", "-a")["items"] and not g.cli("volume", "ls")["items"]
    print("Ten invalid requests refused without provisioning")


def live(row):
    db = row["service"] == "db"
    token = row["invocation"]
    assert len(token) == 32 and token.isalnum()
    assert row["phase"] == "running" and row["image"] == PG and row["published"] is None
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
        fields = dict(
            line.split(":", 1)
            for line in Path("/proc", task, "status").read_text().splitlines()
        )
        assert fields["Uid"].split() == fields["Gid"].split() == ["70"] * 4
        assert int(fields["CapEff"], 16) == 0 and fields["NoNewPrivs"].strip() == "1"
        assert fields["Seccomp"].strip() == "2"
    mounts = {
        f[4]: set(f[5].split(","))
        for f in (
            line.split() for line in (proc / "mountinfo").read_text().splitlines()
        )
    }
    for target in ["/data", "/reports"] if db else ["/input", "/work"]:
        assert {
            "nodev",
            "noexec",
            "nosuid",
            "ro" if target == "/input" else "rw",
        } <= mounts[target]
    assert not g.output("ss", "-lntH", "sport = :5432")
    return proc


def volumes():
    return {v["name"]: v["id"] for v in g.cli("volume", "ls")["items"]}


def committed(count, attempt, ids):
    def done():
        view = ps()
        assert view["phase"] not in ("aborting", "failed"), view
        if view["phase"] != "running" or view["items"][1]["restarts"] != attempt:
            return False
        lines = compose(PUBLIC, "logs", "billing")["items"][0]["lines"]
        return "committed=" + str(100 * count) in lines and any(
            "Read-only file system" in line for line in lines
        )

    g.until(done)
    provider, client = ps()["items"]
    database = live(provider)
    worker = live(client)
    assert (database / "ns/ipc").stat().st_ino != (worker / "ns/ipc").stat().st_ino
    assert (
        {v["name"]: v["id"] for v in provider["storage"]["volumes"]} == ids == volumes()
    )
    assert (database / "root/data/pg/PG_VERSION").read_text().strip() == "16"
    assert (
        database / "root/reports/balance.csv"
    ).read_text() == f"{count},{count * 100}\n"
    assert client["storage"]["input_read_only"]
    assert (worker / "root/input/billing.sql").samefile(SOURCE)
    assert (worker / "root/work/history").read_text() == "start\n" * (attempt + 1)
    assert not SOURCE.with_name("denied").exists()
    print("SQL total", 100 * count, "private markers", attempt + 1, "restarts", attempt)
    return provider, client


def exercise():
    assert g.cli("images")["items"][0]["digest"] == PG.split("@")[1]
    before = image_hashes()
    input_stat = SOURCE.stat()
    content = SOURCE.read_bytes()
    assert (
        hashlib.sha256(content).hexdigest()
        == json.loads((BIN / "hub.json").read_bytes())["input_digest"]
    )
    preflight()
    receipt = change(PUBLIC, "up", "start")
    ids = volumes()
    assert (
        set(ids) == {"billing_database", "billing_exports"}
        and len(set(ids.values())) == 2
    )
    for name, vid in ids.items():
        g.cli("volume", "rm", name, "--id", vid, outcome="conflict")
    provider, client = committed(1, 0, ids)
    work = client["storage"]["work"]
    history = g.STATE / ("work-" + work) / "history"
    inode = history.stat().st_ino
    for attempt in (1, 2):
        old = client["invocation"]
        assert ps()["items"][1] == client and (g.STATE / old / "start").is_file()
        subprocess.run(
            [
                "systemctl",
                "kill",
                "--kill-whom=main",
                "--signal=KILL",
                "skifflet-" + old + ".service",
            ],
            check=True,
            timeout=5,
        )
        db, client = committed(1 + attempt, attempt, ids)
        assert (
            db["invocation"] == provider["invocation"] and old != client["invocation"]
        )
        assert client["storage"]["work"] == work and history.stat().st_ino == inode
        assert not (g.STATE / old / "bundle/rootfs").exists()
        assert change(PUBLIC, "up", "start") == receipt
    down = change(PUBLIC, "down", "stop")
    assert not history.parent.exists() and ids == volumes()
    assert down == change(PUBLIC, "down", "stop")
    for name, vid in ids.items():
        g.cli("volume", "rm", name, "--id", "0" * 32, outcome="conflict")
        g.cli("volume", "rm", name, "--id", vid, outcome="conflict")
    changed = read(PUBLIC, "config")
    changed["services"]["db"]["volumes"].reverse()
    for mount, target in zip(
        changed["services"]["db"]["volumes"], ["/data", "/reports"], strict=True
    ):
        mount["target"] = target
    submit(changed, "swap", "rejected")
    second = change(PUBLIC, "up", "fresh")
    assert second["generation"] != receipt["generation"]
    _, client = committed(4, 0, ids)
    assert client["storage"]["work"] != work
    change(PUBLIC, "down", "finish")
    assert not list(g.STATE.glob("work-*")) and not ps()["items"]
    assert ledger() == 6 and image_hashes() == before
    assert not list(g.STATE.glob("*/bundle/rootfs"))
    assert SOURCE.read_bytes() == content and SOURCE.stat().st_ino == input_stat.st_ino
    print(
        "Fresh work, persistent cluster and export, original input and image hashes verified"
    )
    # Preserve the two synthetic datasets as private evidence outside
    # the volume registry. The engine only removes empty objects by ID.
    evidence = g.STATE / ("evidence-" + RUN)
    evidence.mkdir(mode=0o700)
    for name, vid in ids.items():
        assert g.cli("volume", "inspect", name)["id"] == vid and len(vid) == 32
        path = g.STATE / "volumes" / vid
        item = path / ("pg" if name == "billing_database" else "balance.csv")
        assert (
            list(path.iterdir()) == [item]
            and not item.is_symlink()
            and item.stat().st_uid == 70
        )
        if item.name == "pg":
            assert (item / "PG_VERSION").read_bytes() == b"16\n" and not (
                item / "postmaster.pid"
            ).exists()
        else:
            assert item.read_bytes() == b"4,400\n"
        item.rename(evidence / item.name)
        assert g.cli("volume", "rm", name, "--id", vid)["removed"]
    assert not volumes()
    g.cli("rmi", PG)


def main():
    assert g.BIN == BIN and sys.argv[1:] == []
    g.check_guest()
    g.idle()
    before = g.snapshot()
    session = g.start()
    try:
        assert "compose-mounts" in session["capabilities"]
        exercise()
    finally:
        try:
            if ps()["phase"] != "down":
                change(PUBLIC, "down", "cleanup")
        finally:
            g.stop()
    g.check_guest()
    g.idle()
    assert ledger() == 6 and g.snapshot() == before
    assert not list(g.STATE.glob("*/runtime/*")) and not list(
        (g.STATE / "images").iterdir()
    )
    print("Six collected invocations and original network baseline verified")


if __name__ == "__main__":
    main()
