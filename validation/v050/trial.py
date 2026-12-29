"""ADR 0043 Compose checks. Only run in a fresh, disposable amd64 guest."""

import hashlib
import http.client
import json
import os
import socket
import sqlite3
import subprocess
import time
from pathlib import Path

BIN = Path("/opt/skifflet-v050")
STATE = Path("/var/lib/skifflet-v050")
UNIT = "skifflet-v050.service"
SOCK = Path("/run/skifflet-v050/api.sock")


def cli(*args, outcome="ok"):
    proc = subprocess.run(
        [BIN / "skifflet", *args, "--json"],
        check=False,
        capture_output=True,
        text=True,
        timeout=26,
        cwd=BIN,
    )
    assert proc.stdout, (args, proc.stderr)
    reply = json.loads(proc.stdout)
    assert reply["outcome"] == outcome and reply["version"] == [0, 2], (args, reply)
    assert proc.returncode == (0 if outcome in ("ok", "accepted", "complete") else 1)
    return reply


def until(check):
    end = time.monotonic() + 6
    while time.monotonic() < end:
        if check():
            return
        time.sleep(0.06)
    raise TimeoutError("Expected observation missing")


def start():
    props = [
        "Type=exec",
        "RuntimeDirectory=skifflet-v050",
        "RuntimeDirectoryMode=0700",
        "StateDirectory=skifflet-v050",
        "StateDirectoryMode=0700",
        "UMask=0077",
        "LimitCORE=0",
        "MemoryMax=192M",
        "TasksMax=48",
        "Restart=no",
        "IPAddressDeny=any",
        "IPAddressAllow=127.0.0.1/32 10.42.0.0/24",
    ]
    subprocess.run(
        [
            "systemd-run",
            "--quiet",
            "--collect",
            "--unit",
            UNIT,
            "--setenv=SKIFFLET_OFFLINE=1",
            *["-p" + p for p in props],
            BIN / "skifflet-engine",
            "controller",
        ],
        check=True,
        timeout=12,
    )
    until(SOCK.is_socket)
    return cli("info")["session"]


def stop():
    subprocess.run(["systemctl", "stop", UNIT], check=True, timeout=12)
    until(lambda: not SOCK.exists())


def check_guest():
    if not __debug__ or os.getuid() != 0 or os.uname().machine != "x86_64":
        raise SystemExit("Run with assertions as root in the disposable guest")
    subprocess.run(["systemd-detect-virt", "--vm", "--quiet"], check=True)
    assert not SOCK.exists()
    assert len(Path("/proc/swaps").read_text().splitlines()) == 1
    # Startup watchdogs expire independently after the workload exits.
    until(no_units)


def no_units():
    return not subprocess.check_output(
        [
            "systemctl",
            "list-units",
            "--no-legend",
            "skifflet*.service",
            "s8d*.timer",
            "s8d*.service",
        ]
    ).strip()


LOCAL = ("127.0.0.1", 18080)


def output(*args):
    return subprocess.check_output(args, text=True, timeout=5).strip()


def listeners():
    return output("ss", "-H", "-ltn", "sport = :18080")


def private():
    assert not listeners()
    try:
        with socket.create_connection(LOCAL, timeout=0.5):
            raise AssertionError("unexpected guest route")
    except ConnectionRefusedError:
        pass


def snapshot():
    return (
        output("ip", "-o", "link"),
        output("ip", "route"),
        output("ip", "-6", "route"),
        hashlib.sha256(output("nft", "list", "ruleset").encode()).hexdigest(),
        sorted(output("lsns", "-n", "-t", "net", "-o", "NS").split()),
    )


def idle():
    for proc in Path("/proc").glob("[0-9]*"):
        try:
            assert proc.stat().st_uid not in (65530, 65531, 65532)
        except FileNotFoundError:
            pass


def compose(*args, **kw):
    return cli("compose", *args, **kw)


def request(expected, increment=False):
    conn = http.client.HTTPConnection(*LOCAL, timeout=2)
    try:
        conn.request("POST" if increment else "GET", "/increment" if increment else "/")
        reply = conn.getresponse()
        assert reply.status == 200 and json.loads(reply.read(512)) == {
            "count": expected
        }
    finally:
        conn.close()
    print("POST" if increment else "GET", expected, flush=True)


def volume():
    return cli("volume", "inspect", "counter_data")["id"]


def remove(name, vol, outcome="ok"):
    cli("volume", "rm", name, "--id", vol, outcome=outcome)


def db():
    return sqlite3.connect(f"file:{STATE}/ledger.db?mode=ro", uri=True)


def preflight():
    assert not compose("ps")["items"]
    compose("up", "--request", "missing", outcome="rejected")
    cli("pull", "alpine")
    assert json.loads(
        output(
            BIN / "skifflet", "compose", "-f", BIN / "compose.yaml", "plan", "--local"
        )
    )["execution_supported"]
    foreign = cli("volume", "create", "counter_data")["id"]
    compose("up", "--request", "foreign", outcome="conflict")
    assert volume() == foreign
    remove("counter_data", foreign)
    with socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(LOCAL)
        s.listen(1)
        s.settimeout(1)
        compose("up", "--request", "collision", outcome="conflict")
        with socket.create_connection(LOCAL, timeout=1) as c:
            conn, _ = s.accept()
            with conn:
                conn.sendall(b"guard")
            assert c.recv(16) == b"guard"
    assert not cli("volume", "ls")["items"]
    with db() as conn:
        assert conn.execute("SELECT count(*) FROM attempts").fetchone() == (0,)
    print("Missing image, foreign volume and occupied port refused", flush=True)


def pair():
    view = compose("ps")
    assert view["phase"] == "running", view
    rows = view["items"]
    assert [r["service"] for r in rows] == ["db", "web"]
    assert rows[0]["published"] is None and rows[1]["published"] == "127.0.0.1:18080"
    assert [line.split()[3] for line in listeners().splitlines()] == ["127.0.0.1:18080"]
    assert not output("ss", "-H", "-ltn", "sport = :7070")
    proofs = []
    for row in rows:
        assert row["phase"] == "running" and row["instance"]
        token = row["invocation"]
        proof = json.loads((STATE / token / "verified-network").read_text())
        assert json.loads((STATE / token / "verified-limits").read_text()) == {
            "memory.max": "67108864",
            "pids.max": "32",
            "cpu.max": "50000 100000",
        }
        pid = output(
            "systemctl", "show", f"skifflet-{token}.service", "-p", "MainPID", "--value"
        )
        proc = Path("/proc") / pid
        assert proof["net"] == (proc / "ns/net").stat().st_ino
        flags = dict(
            line.split(":", 1) for line in (proc / "status").read_text().splitlines()
        )
        assert (
            flags["Uid"].split() == ["65532"] * 4
            and flags["Gid"].split() == ["65532"] * 4
        )
        assert (
            int(flags["CapEff"], 16) == 0
            and flags["NoNewPrivs"].strip() == "1"
            and flags["Seccomp"].strip() == "2"
        )
        assert not output("nsenter", "-n", "-t", pid, "ip", "route", "show", "default")
        mounts = {
            line.split()[4]: set(line.split()[5].split(","))
            for line in (proc / "mountinfo").read_text().splitlines()
        }
        assert "ro" in mounts["/"]
        if row["service"] == "db":
            assert {"nodev", "nosuid", "noexec", "rw"} <= mounts["/data"]
        else:
            assert "/data" not in mounts
        proofs.append(proof)
    a, b = proofs
    assert a["generation"] == b["generation"] == rows[0]["invocation"]
    assert (
        a["bridge"] == b["bridge"]
        and len({a["bridge"], a["net"], b["net"], Path("/proc/1/ns/net").stat().st_ino})
        == 4
    )
    assert a["mnt"] != b["mnt"] and a["pid"] != b["pid"]
    return view


def down(key, vol):
    result = compose("down", "--request", key)
    assert not compose("ps")["items"] and not compose("logs")["items"]
    assert not cli("ps")["items"] and volume() == vol
    private()
    return result


def plain(*args):
    return output(BIN / "skifflet", "compose", "-f", BIN / "compose.yaml", *args)


def api_change(action, key, altered=False):
    model = json.loads(plain("config", "--format", "json"))
    if altered:
        model["services"]["web"]["ports"][0]["host_ip"] = "0.0.0.0"
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(6)
        sock.connect(str(SOCK))
        with sock.makefile("rb") as stream:

            def exchange(value):
                data = json.dumps(value, separators=(",", ":")).encode()
                assert len(data) <= 2048
                sock.sendall(len(data).to_bytes(4, "big") + data)
                n = int.from_bytes(stream.read(4), "big")
                assert 0 < n <= 65536
                return json.loads(stream.read(n))

            assert exchange({"versions": [[0, 2]]})["version"] == [0, 2]
            return exchange(
                {
                    "version": [0, 2],
                    "operation": {
                        "op": "compose",
                        "action": {"command": action, "request": key},
                        "project": model,
                    },
                }
            )


def exercise(session):
    preflight()
    initial = cli("image", "inspect", "alpine")
    other = cli("volume", "create", "untouched")["id"]
    assert api_change("up", "mutated", True)["outcome"] == "rejected"
    initial_receipt = api_change("up", "one")
    assert initial_receipt["outcome"] == "pending", initial_receipt
    assert api_change("up", "competing")["outcome"] == "conflict"
    first = compose("up", "-d", "--request", "one")
    assert first["generation"] == initial_receipt["generation"]
    assert api_change("down", "wrong", True)["outcome"] == "rejected"
    assert "127.0.0.1:18080" in plain("ps")
    print("Refused altered models and overlapping up, resumed the accepted operation")
    a = pair()
    assert first["generation"] == a["generation"]
    vol = volume()
    remove("counter_data", vol, "conflict")
    request(0)
    request(1, True)
    request(2, True)
    request(2)
    assert compose("up", "--request", "one") == first
    assert compose("up")["generation"] == first["generation"] and pair() == a
    compose("down", "--request", "one", outcome="conflict")
    until(lambda: "db commit count=2" in compose("logs", "db")["items"][0]["lines"])
    until(
        lambda: (
            "web POST /increment count=2" in compose("logs", "web")["items"][0]["lines"]
        )
    )
    assert [r["service"] for r in compose("logs")["items"]] == ["db", "web"]
    print(
        "Repeated up preserved both invocations and instances, logs verified",
        flush=True,
    )
    assert "web | web POST /increment count=2" in plain("logs", "web")
    stopped = down("stop-one", vol)
    db_done, web_done = [
        (STATE / row["invocation"] / "result").stat().st_mtime_ns for row in a["items"]
    ]
    assert web_done <= db_done
    down("again", vol)
    assert compose("up", "--request", "one") == first and not compose("ps")["items"]
    assert compose("up", "--request", "two")["generation"] != first["generation"]
    b = pair()
    assert not {v["invocation"] for v in a["items"]} & {
        v["invocation"] for v in b["items"]
    }
    assert compose("down", "--request", "stop-one") == stopped and pair() == b
    assert volume() == vol
    request(2)
    request(3, True)
    subprocess.run(
        ["systemctl", "kill", "--kill-whom=main", "--signal=KILL", UNIT],
        check=True,
        timeout=5,
    )
    until(lambda: not SOCK.exists() and not listeners())
    until(lambda: not output("systemctl", "list-units", "--no-legend", UNIT))
    assert start() == session
    until(lambda: compose("ps")["phase"] == "failed")
    private()
    compose("up", "--request", "ambiguous", outcome="conflict")
    down("recover", vol)
    compose("up", "--request", "three")
    pair()
    request(3)
    request(4, True)
    request(4)
    down("end", vol)
    assert (STATE / "volumes" / vol / "count").read_bytes() == (4).to_bytes(8, "big")
    assert cli("volume", "inspect", "untouched")["id"] == other
    assert cli("image", "inspect", "alpine") == initial
    remove("counter_data", vol)
    remove("untouched", other)
    print(
        "Recovered after controller loss, retained volume until explicit removal",
        flush=True,
    )


def main():
    check_guest()
    idle()
    private()
    assert not STATE.exists()
    assert not output("ss", "-H", "-ltn", "sport = :7070")
    before = snapshot()
    session = start()
    try:
        exercise(session)
    finally:
        if SOCK.exists():
            try:
                if compose("ps")["phase"] in ("running", "failed"):
                    compose("down", "--request", "safety-stop")
            finally:
                stop()
    check_guest()
    idle()
    private()
    assert snapshot() == before
    assert not list((STATE / "volumes").iterdir())
    assert not list(STATE.glob("*/runtime/*"))
    assert not list(Path("/sys/fs/cgroup/skifflet.slice").glob("skifflet-*.service"))
    with db() as conn:
        assert conn.execute("pragma integrity_check").fetchone() == ("ok",)
        rows = conn.execute("select resolved,progress from attempts").fetchall()
        assert len(rows) == 6 and all(r and json.loads(p)["clean"] for r, p in rows)
        assert conn.execute(
            "select count(*) from counter_runs where phase='down'"
        ).fetchone() == (3,)
        assert conn.execute(
            "select count(*) from counter_receipts where outcome!='ok'"
        ).fetchone() == (0,)
        assert conn.execute("select count(*) from counter_receipts").fetchone() == (8,)
        print(
            "Six clean jobs, three generations, project receipts",
            conn.execute("select count(*) from counter_receipts").fetchone()[0],
        )


if __name__ == "__main__":
    main()
