"""ADR 0051 checks for a dedicated disposable Linux amd64 guest."""

import copy
import hashlib
import http.client
import json
import socket
import sqlite3
import struct
import subprocess
import sys
import time
import uuid
from pathlib import Path

BIN = Path("/opt/skifflet-v0130")
sys.path.insert(0, str(BIN))
import guest as g
import network_guest as net

PUBLIC = "compose.yaml"
VOL = "invoices_ledger"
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


def preflight(model):
    before = g.cli("ps", "-a")["items"]
    for field, value in [
        ("privileged", True),
        ("networks", {"host": None}),
        ("network_mode", "host"),
        ("image", "node:22-alpine"),
        ("image", "node@sha256:" + "a" * 64),
        ("restart", "on-failure:3"),
        ("mem_limit", "512m"),
        ("environment", {"PATH": "/tmp"}),
        ("healthcheck", {"test": ["CMD", "sh"]}),
        ("ports", [{**model["services"]["api"]["ports"][0], "host_ip": "0.0.0.0"}]),
    ]:
        bad = copy.deepcopy(model)
        bad["services"]["api"][field] = value
        submit(bad, "bad", "rejected")
    for field, value in [("target", "/etc"), ("type", "bind"), ("source", "../host")]:
        bad = copy.deepcopy(model)
        bad["services"]["sales"]["volumes"][0][field] = value
        submit(bad, "bad", "rejected")
    bad = copy.deepcopy(model)
    bad["volumes"]["ledger"]["external"] = True
    submit(bad, "bad", "rejected")
    net.private()
    with socket.socket() as guard:
        guard.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        guard.bind(net.LOCAL)
        guard.listen(1)
        guard.settimeout(1)
        change(PUBLIC, "up", "start", "conflict")
        with socket.create_connection(net.LOCAL, timeout=1) as client:
            conn, _ = guard.accept()
            with conn:
                conn.sendall(b"existing")
                assert client.recv(32) == b"existing"
    assert before == g.cli("ps", "-a")["items"]
    assert not g.cli("volume", "ls")["items"]
    print("Fourteen invalid API requests and a port collision, no partial launch")


def services(file, names, network):
    view = compose(file, "ps")
    assert (
        view["phase"] == "running" and [s["service"] for s in view["items"]] == names
    ), view
    ids = []
    for index, row in enumerate(view["items"]):
        public = file == PUBLIC and index == 1
        assert row["phase"] == "running" and row["network"] == network
        assert row["published"] == ("127.0.0.1:18080" if public else None)
        token = row["invocation"]
        ids.append(token)
        proof = net.live(token, row["service"], public, readonly=not public)
        assert proof["generation"] == view["generation"]
        limits = json.loads((g.STATE / token / "verified-limits").read_text())
        assert limits == {
            "cpu.max": ["25000 100000", "75000 100000"][index],
            "memory.max": str([96, 192][index] << 20),
            "pids.max": ["16", "48"][index],
        }
    assert ids[0] == view["generation"] and ids[0] != ids[1]
    return ids


def logged(file, name, line):
    def seen():
        rows = compose(file, "logs", name)["items"]
        assert len(rows) == 1 and rows[0]["service"] == name
        return line in rows[0]["lines"]

    g.until(seen)


def ps():
    return compose(PUBLIC, "ps")


def get(path):
    conn = http.client.HTTPConnection(*net.LOCAL, timeout=2)
    try:
        conn.request("GET", path)
        r = conn.getresponse()
        assert r.status == 200
        return r.read().decode()
    finally:
        conn.close()


def expect(total):
    def ready():
        try:
            return get("/total") == f"total={total}"
        except (OSError, http.client.HTTPException):
            return False

    g.until(ready)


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


def check_services():
    db, api = services(PUBLIC, ["sales", "api"], "invoices_backend")
    provider, client = ps()["items"]
    assert provider["health"] == "healthy" and client["health"] == "none"
    assert provider["storage"]["id"] == g.cli("volume", "inspect", VOL)["id"]
    unit = f"skifflet-{db}.service"
    pid = g.output("systemctl", "show", unit, "-p", "MainPID", "--value")
    mounts = (Path("/proc") / pid / "mountinfo").read_text().splitlines()
    assert any(
        x.split()[4] == "/data"
        and {"rw", "nodev", "noexec", "nosuid"} <= set(x.split()[5].split(","))
        for x in mounts
    )
    assert (g.STATE / api / "bundle/rootfs/work/started").read_text() == "fresh"
    return db, api


def fail(row):
    assert row["service"] == "api" and row["phase"] == "running"
    token = row["invocation"]
    assert (
        len(token) == 32 and token.isalnum() and (g.STATE / token / "start").is_file()
    )
    assert row == ps()["items"][1]
    subprocess.run(
        [
            "systemctl",
            "kill",
            "--kill-whom=main",
            "--signal=KILL",
            f"skifflet-{token}.service",
        ],
        check=True,
        timeout=5,
    )


def exercise():
    model = read(PUBLIC, "config")
    plan = read(PUBLIC, "plan", "--local")
    assert plan["execution_supported"] and plan["start_order"] == ["sales", "api"]
    assert plan["runtime_policy"]["requires_stateful_grant"]
    assert plan["volumes"] and all(s["local"] == "verified" for s in plan["services"])
    preflight(model)
    before = image_hashes()
    # Observe the provider running with a negative check, while API stays held.
    submit(model, "start", "pending")

    def held():
        state = ps()
        sales, api = state["items"]
        if sales["health"] in ("degraded", "unhealthy"):
            assert sales["phase"] == "running" and api["phase"] == "held"
            assert not (g.STATE / api["invocation"] / "start").exists()
            return True
        assert state["phase"] == "starting", state
        return False

    g.until(held)
    first = change(PUBLIC, "up", "start")
    expect(0)
    db, api = check_services()
    vol = g.cli("volume", "inspect", VOL)["id"]
    g.cli("volume", "rm", VOL, "--id", vol, outcome="conflict")
    assert get("/invoice") == "total=100"
    logged(PUBLIC, "api", "invoice 100")
    assert get("/pause") == "total=100"
    g.until(lambda: ps()["items"][0]["health"] == "unhealthy")
    assert get("/resume") == "total=100"
    g.until(lambda: ps()["items"][0]["health"] == "healthy")
    assert (db, api) == check_services()
    print("Held API until healthy, committed 100, recovered health without restart")
    for n in range(3):
        current = ps()["items"][1]
        assert current["restarts"] == n and current["invocation"] == api
        fail(current)
        if n < 2:

            def replaced(n=n):
                state = ps()
                assert state["phase"] != "failed", state
                return (
                    state["phase"] == "running"
                    and state["items"][1]["restarts"] == n + 1
                )

            g.until(replaced)
            expect(100)
            same, new = check_services()
            assert (
                db == same
                and api != new
                and not (g.STATE / api / "bundle/rootfs").exists()
            )
            api = new
            assert change(PUBLIC, "up", "start") == first
            assert ps()["items"][1]["restarts"] == n + 1
            print("Replacement", n + 1, "verified on the same port with a fresh root")
    g.until(lambda: ps()["phase"] == "failed")
    assert ps()["items"][1]["restarts"] == 2
    assert change(PUBLIC, "up", "start") == first
    change(PUBLIC, "up", "exhausted", "conflict")
    net.private()
    change(PUBLIC, "down", "reset")
    second = change(PUBLIC, "up", "second")
    assert first["generation"] != second["generation"]
    expect(100)
    assert get("/invoice") == "total=200"
    assert g.cli("volume", "inspect", VOL)["id"] == vol
    down = change(PUBLIC, "down", "stop")
    assert change(PUBLIC, "down", "stop") == down
    net.private()
    third = change(PUBLIC, "up", "third")
    assert third["generation"] != second["generation"]
    expect(200)
    assert g.cli("volume", "inspect", VOL)["id"] == vol
    change(PUBLIC, "down", "final")
    assert change(PUBLIC, "up", "third") == third
    time.sleep(2)
    assert not ps()["items"] and not g.cli("ps")["items"]
    net.private()
    assert before == image_hashes()
    file = g.STATE / "volumes" / vol / "sales.db"
    assert file.is_file() and not file.is_symlink()
    with sqlite3.connect(f"file:{file}?mode=ro", uri=True) as conn:
        assert conn.execute("pragma integrity_check").fetchone() == ("ok",)
        assert conn.execute("select count(*),sum(amount) from sales").fetchone() == (
            2,
            200,
        )
    conn.close()
    g.cli("volume", "rm", VOL, "--id", "0" * 32, outcome="conflict")
    assert g.cli("volume", "rm", VOL, "--id", vol)["removed"]
    assert not g.cli("volume", "ls")["items"] and not file.parent.exists()
    print(
        "Budget exhausted, volume persisted across down/up, image bytes unchanged, explicit removal verified"
    )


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


def main():
    assert g.BIN == BIN == net.BIN and sys.argv[1:] in (["pull"], ["run"])
    online = sys.argv[1] == "pull"
    g.check_guest()
    g.idle()
    assert g.STATE.exists() != online
    before = g.snapshot()
    prior = 0 if online else ledger()
    session = g.start(online)
    try:
        assert ("stateful-compose" in session["capabilities"]) != online
        if online:
            net.pull()
        else:
            exercise()
            assert ledger() == prior + 8
            for ref in [net.NODE, net.PYTHON]:
                g.cli("rmi", ref)
    finally:
        try:
            if not online:
                if not g.SOCK.exists():
                    g.start()
                for file in [PUBLIC]:
                    state = compose(file, "ps")
                    if state["phase"] != "down":
                        print("Cleanup", state)
                        change(file, "down", "cleanup")
        finally:
            g.stop()
    g.check_guest()
    g.idle()
    assert g.snapshot() == before
    if not online:
        assert ledger() == prior + 8
        assert not list((g.STATE / "images").iterdir()) and not list(
            g.STATE.glob("*/runtime/*")
        )
        assert not list(
            Path("/sys/fs/cgroup/skifflet.slice").glob("skifflet-*.service")
        )
        print("Eight clean attempts and no pending project receipts")
    print("Guest network baseline verified")


if __name__ == "__main__":
    main()
