"""ADR 0050 checks for a dedicated disposable Linux amd64 guest."""

import copy
import json
import socket
import sqlite3
import struct
import subprocess
import sys
import uuid
from pathlib import Path

BIN = Path("/opt/skifflet-v0120")
sys.path.insert(0, str(BIN))
import guest as g
import network_guest as net

PUBLIC = "compose.yaml"
PRIVATE = "private.yaml"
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
            assert len(raw) <= 2048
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
        ("read_only", False),
        ("mem_limit", "512m"),
        ("environment", {"PATH": "/tmp"}),
        ("depends_on", {"sales": {"condition": "service_healthy", "required": True}}),
        ("ports", [{**model["services"]["api"]["ports"][0], "host_ip": "0.0.0.0"}]),
    ]:
        bad = copy.deepcopy(model)
        bad["services"]["api"][field] = value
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
    print("Ten invalid API requests and a port collision, no partial launch")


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
        proof = net.live(token, row["service"], public)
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


def exercise():
    model = read(PUBLIC, "config")
    for file, order in [(PUBLIC, ["sales", "api"]), (PRIVATE, ["ledger", "worker"])]:
        plan = read(file, "plan", "--local")
        assert plan["execution_supported"] and plan["start_order"] == order, plan
        assert plan["shutdown_order"] == order[::-1] and all(
            s["local"] == "verified" for s in plan["services"]
        )
    preflight(model)
    first = change(PUBLIC, "up", "start")
    ids = services(PUBLIC, ["sales", "api"], "invoices_backend")
    net.expect(b"total=100")
    logged(PUBLIC, "api", "invoice 100")
    assert len(compose(PUBLIC, "logs")["items"]) == 2
    assert change(PUBLIC, "up", "start") == first
    assert change(PUBLIC, "up", "reuse")["generation"] == first["generation"]
    assert ids == [s["invocation"] for s in compose(PUBLIC, "ps")["items"]]
    changed = copy.deepcopy(model)
    changed["services"]["api"]["mem_limit"] = "160m"
    submit(changed, "start", "conflict")
    submit(changed, "changed", "conflict")
    submit(changed, "wrong-down", "conflict", "down")
    change(PRIVATE, "up", "busy", "conflict")
    assert not compose(PRIVATE, "ps")["items"]
    for op in ["stop", "rm"]:
        g.cli(op, ids[0], "--request", RUN + op, outcome="conflict")
    g.cli("rmi", net.PYTHON, outcome="conflict")
    net.expect(b"total=100")
    print("Identical up, fresh-key reuse, scoped logs and ownership checks passed")
    down = change(PUBLIC, "down", "stop")
    assert down == change(PUBLIC, "down", "stop")
    change(PUBLIC, "down", "again")
    assert not compose(PUBLIC, "ps")["items"]
    net.private()
    for token in ids:
        result = g.cli("inspect", token, outcome="complete")
        assert result["clean"] and result["result"]["code"] == 0
    change(PRIVATE, "up", "reports")
    services(PRIVATE, ["ledger", "worker"], "reports_default")
    logged(PRIVATE, "worker", "private 100")
    net.private()
    change(PRIVATE, "down", "reports-down")
    print("Renamed private project reached SQLite via ledger with no publication")
    second = change(PUBLIC, "up", "second")
    assert second["generation"] != first["generation"]
    assert change(PUBLIC, "down", "stop") == down
    net.expect(b"total=100")
    subprocess.run(
        ["systemctl", "kill", "--kill-whom=main", "--signal=KILL", g.UNIT],
        check=True,
        timeout=5,
    )
    g.until(lambda: not g.SOCK.exists() and not net.listeners())
    g.until(lambda: not g.output("systemctl", "list-units", "--no-legend", g.UNIT))
    g.start()
    g.until(lambda: compose(PUBLIC, "ps")["phase"] == "failed")
    assert change(PUBLIC, "up", "second") == second
    net.private()
    change(PUBLIC, "down", "reconcile")
    change(PUBLIC, "up", "recovered")
    net.expect(b"total=100")
    change(PUBLIC, "down", "final")
    net.private()
    print("Controller loss, detached replay and new generation verified")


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
        assert ("oci-compose" in session["capabilities"]) != online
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
                for file in [PUBLIC, PRIVATE]:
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
