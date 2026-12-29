"""ADR 0042 network checks. Only run in a fresh, disposable amd64 guest."""

import hashlib
import json
import os
import socket
import sqlite3
import subprocess
import time
from pathlib import Path

BIN = Path("/opt/skifflet-v040")
STATE = Path("/var/lib/skifflet-v040")
UNIT = "skifflet-v040.service"
SOCK = Path("/run/skifflet-v040/api.sock")


def cli(*args, outcome="ok"):
    proc = subprocess.run(
        [BIN / "skifflet", *args, "--json"],
        check=False,
        capture_output=True,
        text=True,
        timeout=20,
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
        "RuntimeDirectory=skifflet-v040",
        "RuntimeDirectoryMode=0700",
        "StateDirectory=skifflet-v040",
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
PUBLISH = ("--publish", "127.0.0.1:18080:8080")
NETWORK = ("--network", "lab")
ids = []


def output(*args):
    return subprocess.check_output(args, text=True, timeout=5).strip()


def run(key, role, publish=(), outcome="accepted"):
    reply = cli(
        "run",
        "alpine",
        "--request",
        key,
        *NETWORK,
        *publish,
        "--",
        role,
        outcome=outcome,
    )
    if outcome == "accepted":
        token = reply["invocation"]
        if token not in ids:
            ids.append(token)
        return token


def finish(token):
    info = cli("wait", token, outcome="complete")
    lines = cli("logs", token)["lines"]
    print(token[:6], info["result"], lines, flush=True)
    assert info["result"]["source"] == "main" and info["result"]["code"] == 0, info
    assert json.loads((STATE / token / "verified-limits").read_text()) == {
        "cpu.max": "50000 100000",
        "memory.max": "67108864",
        "pids.max": "32",
    }
    return info


def clean(token):
    cli("rm", token, "--request", "rm-" + token, outcome="accepted")
    until(lambda: cli("inspect", token, outcome="complete")["clean"])
    assert not list((STATE / token / "runtime").iterdir())
    assert not (
        Path("/sys/fs/cgroup/skifflet.slice") / f"skifflet-{token}.service"
    ).exists()


def listeners():
    return output("ss", "-H", "-ltn", "sport = :18080")


def private():
    assert not listeners()
    try:
        with socket.create_connection(LOCAL, timeout=0.5):
            raise AssertionError("unexpected guest route")
    except ConnectionRefusedError:
        pass


def http(token):
    assert [line.split()[3] for line in listeners().splitlines()] == ["127.0.0.1:18080"]
    with socket.create_connection(LOCAL, timeout=1) as sock:
        sock.sendall(b"GET / HTTP/1.1\r\nHost: localhost\r\n\r\n")
        data = sock.makefile("rb").read(512)
    assert data.startswith(b"HTTP/1.0 200 OK") and data.endswith(
        f"skifflet-web {token}\n".encode()
    ), data


def collision():
    with socket.socket() as guard:
        guard.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        guard.bind(LOCAL)
        guard.listen(1)
        guard.settimeout(1)
        run("published", "web", PUBLISH, "conflict")
        with socket.create_connection(LOCAL, timeout=1) as sock:
            conn, _ = guard.accept()
            with conn:
                conn.sendall(b"existing")
            assert sock.recv(32) == b"existing"
    print("Collision preserved existing listener", flush=True)


def web(key, publish=()):
    token = run(key, "web", publish)
    until(
        lambda: any(
            row["invocation"] == token and row["phase"] == "running"
            for row in cli("ps")["items"]
        )
    )
    until(lambda: "web listening " + token in cli("logs", token)["lines"])
    info = cli("inspect", token)["network"]
    assert info["attached"] and info["generation"] == token
    assert (
        info["requested"]
        == info["published"]
        == ("127.0.0.1:18080" if publish else None)
    )
    pid = output(
        "systemctl", "show", f"skifflet-{token}.service", "-p", "MainPID", "--value"
    )
    proc = Path("/proc") / pid
    status = dict(
        line.split(":", 1) for line in (proc / "status").read_text().splitlines()
    )
    assert (
        status["Uid"].split() == ["65532"] * 4
        and status["Gid"].split() == ["65532"] * 4
    )
    assert (
        int(status["CapEff"], 16) == 0
        and status["NoNewPrivs"].strip() == "1"
        and status["Seccomp"].strip() == "2"
    )
    for ns in ("net", "mnt", "pid"):
        assert os.readlink(proc / "ns" / ns) != os.readlink(Path("/proc/1/ns") / ns)
    assert {
        line.split(":")[0].strip()
        for line in (proc / "net/dev").read_text().splitlines()[2:]
    } == {"lo", "eth0"}
    assert not output("nsenter", "-n", "-t", pid, "ip", "route", "show", "default")
    assert not output(
        "nsenter", "-n", "-t", pid, "ip", "-6", "route", "show", "default"
    )
    proof = evidence(token)
    assert (proc / "ns/net").stat().st_ino == proof["net"]
    workers = [
        pid
        for pid in Path(
            "/sys/fs/cgroup/system.slice/skifflet-v040.service/cgroup.procs"
        )
        .read_text()
        .split()
        if Path("/proc", pid).stat().st_uid == 65530
    ]
    (worker,) = workers
    helper = Path("/proc") / worker
    assert (helper / "ns/net").stat().st_ino == proof["bridge"]
    flags = dict(
        line.split(":", 1) for line in (helper / "status").read_text().splitlines()
    )
    assert int(flags["CapEff"], 16) == 0 and flags["NoNewPrivs"].strip() == "1"
    assert not output("nsenter", "-n", "-t", worker, "ip", "route", "show", "default")
    print("Web", key, "bound", info["published"], flush=True)
    return token


def evidence(token):
    return json.loads((STATE / token / "verified-network").read_text())


def client(key, owner):
    peer = run(key, "client")
    info = finish(peer)["network"]
    server, client = evidence(owner), evidence(peer)
    assert server["generation"] == client["generation"] == owner
    assert server["bridge"] == client["bridge"]
    assert (
        len(
            {
                server["bridge"],
                server["net"],
                client["net"],
                Path("/proc/1/ns/net").stat().st_ino,
            }
        )
        == 4
    )
    for kind in ("mnt", "pid"):
        assert server[kind] != client[kind]
    assert (
        info["generation"] == owner
        and info["role"] == "client"
        and info["published"] is None
    )
    expected = [
        "dns missing NXDOMAIN",
        "dns web 10.42.0.2",
        f"http web:8080 200 {owner}",
    ]
    until(lambda: cli("logs", peer)["lines"] == expected)
    clean(peer)


def retire(owner):
    cli("stop", owner, "--request", "stop-" + owner, outcome="accepted")
    assert finish(owner)["network"]["published"] is None
    until(lambda: not listeners())
    private()
    run("absent-" + owner, "client", outcome="conflict")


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


def main():
    check_guest()
    assert not STATE.exists()
    assert not output("ss", "-H", "-ltn", "sport = :8080")
    idle()
    private()
    before = snapshot()
    session = start()
    try:
        assert "labnetwork" in session["capabilities"]
        cli("pull", "alpine")
        image = cli("image", "inspect", "alpine")
        for spec in ("0.0.0.0:18080:8080", "127.0.0.1:18080:80", "[::1]:18080:8080"):
            run("bad", "web", ("--publish", spec), "rejected")
        run("bad", "client", PUBLISH, "rejected")
        run("no-web", "client", outcome="conflict")
        collision()
        first = web("private")
        private()
        client("first", first)
        private()
        run("duplicate", "web", PUBLISH, "conflict")
        retire(first)
        second = web("published", PUBLISH)
        assert second != first and run("published", "web", PUBLISH) == second
        run("published", "web", outcome="conflict")
        http(second)
        with socket.create_connection(LOCAL, timeout=1) as probe:
            probe.sendall(b"GET /other HTTP/1.0\r\n\r\n")
            assert not probe.recv(512)
        client("second", second)
        clean(first)
        assert run("private", "web") == first
        http(second)
        retire(second)
        third = web("replacement", PUBLISH)
        assert third != second
        clean(second)
        http(third)
        client("third", third)
        subprocess.run(
            ["systemctl", "kill", "--kill-whom=main", "--signal=KILL", UNIT],
            check=True,
            timeout=5,
        )
        until(lambda: not SOCK.exists() and not listeners())
        private()
        until(lambda: not output("systemctl", "list-units", "--no-legend", UNIT))
        assert start() == session
        assert finish(third)["stop_requested"]
        assert run("replacement", "web", PUBLISH) == third
        private()
        clean(third)
        last = web("recovered", PUBLISH)
        http(last)
        client("last", last)
        retire(last)
        clean(last)
        ordinary = cli(
            "run",
            "alpine",
            "--request",
            "offline",
            "--",
            "id",
            "-u",
            outcome="accepted",
        )["invocation"]
        ids.append(ordinary)
        assert "network" not in finish(ordinary)
        clean(ordinary)
        assert cli("image", "inspect", "alpine") == image and not cli("ps")["items"]
    finally:
        if SOCK.exists():
            for token in ids:
                if any(x["invocation"] == token for x in cli("ps")["items"]):
                    cli("stop", token, "--request", "end-" + token, outcome="accepted")
            stop()
    check_guest()
    private()
    idle()
    assert not output("ss", "-H", "-ltn", "sport = :8080")
    assert snapshot() == before, "host network drift"
    assert not list(Path("/sys/fs/cgroup/skifflet.slice").glob("skifflet-*.service"))
    with sqlite3.connect(f"file:{STATE}/ledger.db?mode=ro", uri=True) as db:
        assert db.execute("pragma integrity_check").fetchone() == ("ok",)
        rows = db.execute("select id,resolved,progress from attempts").fetchall()
        assert len(rows) == len(ids) == 9 and all(
            r and json.loads(p)["clean"] for _, r, p in rows
        )
        count = db.execute("select count(*) from receipts").fetchone()[0]
        assert count == 21, count
        print(
            "Verified 9 clean jobs, 21 receipts, unchanged host network and no remaining units"
        )


if __name__ == "__main__":
    main()
