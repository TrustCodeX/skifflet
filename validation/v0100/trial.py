"""ADR 0048 acceptance checks. Only for a disposable amd64 guest."""

import json
import os
import socket
import sqlite3
import struct
import sys
from pathlib import Path

BIN = Path("/opt/skifflet-v0100")
sys.path.insert(0, str(BIN))
import guest as g

NODE = "node@sha256:b68355f52e69a1401b0dfa53f8655f4fe906cf92729e6a5a4b25966de109c975"
PYTHON = (
    "python@sha256:8f4d8ec8d5b2dfa4e337d6d8daf296a1f71203635ba2a1986873e3f617ec8391"
)
JS = """const rows=JSON.parse('[[2,35],[3,10]]');const total=rows.reduce((n,[qty,price])=>n+qty*price,0);console.log(process.env.REPORT+':'+total);setTimeout(()=>{},10000)"""
SQL = """import os,sqlite3,time;db=sqlite3.connect(':memory:');q='WITH sales(n,v) AS (VALUES(2,35),(3,10)) SELECT sum(n*v) FROM sales';print(os.environ['REPORT'],db.execute(q).fetchone()[0],os.environ['LANG'],flush=True);time.sleep(9)"""


def pull():
    assert not g.cli("images")["items"]
    g.cli("pull", "node:22-alpine", outcome="rejected")
    for ref in (NODE, PYTHON):
        result = g.cli("pull", ref)
        assert not result["cached"] and result["digest"] == ref.split("@")[1]
        info = g.cli("image", "inspect", ref)
        assert info["digest"] == result["digest"] and len(info["layers"]) == 4
        assert 10 << 20 < info["compressed_layer_bytes"] <= 128 << 20
        print(
            ref.split("@")[0],
            info["compressed_layer_bytes"],
            "compressed bytes verified",
        )


def reject(options):
    # Send a direct request to exercise the controller independently of CLI parsing.
    with socket.socket(socket.AF_UNIX) as peer:
        peer.settimeout(8)
        peer.connect(str(g.SOCK))

        def exchange(body):
            raw = json.dumps(body).encode()
            peer.sendall(struct.pack(">I", len(raw)) + raw)
            (n,) = struct.unpack(">I", peer.recv(4, socket.MSG_WAITALL))
            assert 0 < n <= 65536
            return json.loads(peer.recv(n, socket.MSG_WAITALL))

        version = exchange({"versions": [[0, 2]]})["version"]
        op = {
            "op": "run",
            "image": PYTHON,
            "command": ["python3", "-V"],
            "request": "invalid",
            "options": options,
        }
        assert exchange({"version": version, "operation": op})["outcome"] == "rejected"


def inspect(receipt, limits, exe, env):
    token = receipt["invocation"]
    ns = g.live(receipt)
    view = g.cli("inspect", token)
    assert view["resources"] == limits
    assert view["environment_keys"] == sorted(env)
    assert all(v not in json.dumps(view) for v in env.values())
    leaf = (
        Path("/sys/fs/cgroup/skifflet.slice") / f"skifflet-{token}.service" / "workload"
    )
    expected = {
        "cpu.max": f"{limits['cpu_millis'] * 100} 100000",
        "pids.max": str(limits["pids"]),
        "memory.max": str(limits["memory_mib"] << 20),
    }
    assert json.loads((g.STATE / token / "verified-limits").read_bytes()) == expected
    assert {k: (leaf / k).read_text().strip() for k in expected} == expected
    pid = g.output(
        "systemctl", "show", f"skifflet-{token}.service", "-p", "MainPID", "--value"
    )
    proc = Path("/proc") / pid
    assert os.path.samefile(proc / "exe", g.STATE / token / "bundle/rootfs" / exe)
    pairs = (proc / "environ").read_bytes().split(b"\0")
    for k, v in env.items():
        assert [s for s in pairs if s.startswith(k.encode() + b"=")] == [
            f"{k}={v}".encode()
        ]
    assert not any(s.startswith(b"SKIFFLET_") for s in pairs)
    if exe.endswith("/node"):
        assert view["oci"]["script"] == "usr/local/bin/docker-entrypoint.sh"
        assert (
            view["oci"]["executable"] == "bin/busybox" and view["oci"]["handoff"] == exe
        )
    print(exe, expected, "verified")
    return ns


def collect(token):
    g.cli("rm", token, "--request", "collect-" + token, outcome="accepted")
    g.until(lambda: g.cli("inspect", token, outcome="complete")["clean"])


def exercise():
    assert len(g.cli("images")["items"]) == 2
    for options in [
        {"memory_mib": 257},
        {"cpu_millis": 1001},
        {"pids": 65},
        {"env": ["PATH=/tmp"]},
        {"env": ["OTHER=1"]},
        {"env": ["REPORT=a", "REPORT=b"]},
    ]:
        reject(options)
    assert not g.cli("ps", "-a")["items"]
    print("Six direct API denials without admission")
    a = [
        "run",
        "--cpus",
        "0.75",
        "--memory",
        "192m",
        "--pids-limit",
        "48",
        "-e",
        "REPORT=invoice-js",
        NODE,
        "--request",
        "invoice",
        "--",
        "node",
        "-e",
        JS,
    ]
    b = [
        "run",
        "--memory=96m",
        "--cpus=0.25",
        "--pids-limit=16",
        "--env",
        "REPORT=invoice-db",
        "-e",
        "LANG=C.utf8",
        PYTHON,
        "--request",
        "database",
        "--",
        "python3",
        "-c",
        SQL,
    ]
    node = g.cli(*a, outcome="accepted")
    py = g.cli(*b, outcome="accepted")
    first = inspect(
        node,
        {"memory_mib": 192, "cpu_millis": 750, "pids": 48},
        "usr/local/bin/node",
        {"REPORT": "invoice-js"},
    )
    second = inspect(
        py,
        {"memory_mib": 96, "cpu_millis": 250, "pids": 16},
        "usr/local/bin/python3.13",
        {"REPORT": "invoice-db", "LANG": "C.utf8"},
    )
    assert first != second and len(g.cli("ps")["items"]) == 2
    assert g.cli(*a, outcome="accepted") == node
    for old, new in [("192m", "128m"), ("REPORT=invoice-js", "REPORT=other")]:
        g.cli(*(new if item == old else item for item in a), outcome="conflict")
    for receipt, expected in [(node, "invoice-js:100"), (py, "invoice-db 100 C.utf8")]:
        token = receipt["invocation"]
        result = g.cli("wait", token, outcome="complete")
        assert result["result"]["code"] == 0 and result["result"]["source"] == "main"
        g.until(
            lambda token=token, expected=expected: (
                expected in g.cli("logs", token)["lines"]
            )
        )
        collect(token)
        print(expected, "exit 0")
    g.foreground(
        "-e",
        "REPORT=cli",
        "--memory",
        "128m",
        PYTHON,
        "python3",
        "-c",
        "import os;print(os.environ['REPORT'])",
        expected="cli",
    )
    for ref in (NODE, PYTHON):
        g.cli("rmi", ref)


def main():
    assert sys.argv[1:] in (["pull"], ["run"]) and g.BIN == BIN
    online = sys.argv[1] == "pull"
    g.check_guest()
    g.idle()
    assert g.STATE.exists() != online
    before = g.snapshot()
    session = g.start(online)
    try:
        assert "launch-options" in session["capabilities"]
        if online:
            pull()
        else:
            exercise()
    finally:
        try:
            for item in g.cli("ps", "-a")["items"]:
                if item["clean"]:
                    continue
                token = item["invocation"]
                print(
                    "Trial cleanup", item["phase"], g.cli("logs", token)["lines"][-4:]
                )
                g.cli("stop", token, "--request", "cancel-" + token, outcome="accepted")
                g.cli("wait", token, outcome="complete")
                collect(token)
        finally:
            g.stop()
    if not online:
        g.start()
        try:
            history = g.cli("ps", "-a")["items"]
            assert len(history) == 3
            views = [
                g.cli("inspect", row["invocation"], outcome="complete")
                for row in history
            ]
            assert sorted(v["resources"]["memory_mib"] for v in views) == [96, 128, 192]
            assert all(v["clean"] for v in views)
        finally:
            g.stop()
        with sqlite3.connect(f"file:{g.STATE}/ledger.db?mode=ro", uri=True) as db:
            assert db.execute("pragma integrity_check").fetchone() == ("ok",)
            rows = db.execute("select resolved,progress from attempts").fetchall()
            assert len(rows) == 3 and all(r and json.loads(p)["clean"] for r, p in rows)
        assert not list((g.STATE / "images").iterdir())
        assert not list(g.STATE.glob("*/runtime/*"))
        assert not list(
            Path("/sys/fs/cgroup/skifflet.slice").glob("skifflet-*.service")
        )
        print("Three clean attempts and recovered resource settings")
    g.check_guest()
    g.idle()
    assert g.snapshot() == before
    print("No guest network drift")


if __name__ == "__main__":
    main()
