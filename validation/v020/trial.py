"""Destructive only to this fresh, manually selected lab session. Run in a disposable VM."""

import json
import os
import socket
import sqlite3
import subprocess
import time
from pathlib import Path

BIN = Path("/opt/skifflet-v020")
STATE = Path("/var/lib/skifflet-v020")
UNIT = "skifflet-v020.service"
SOCK = Path("/run/skifflet-v020/api.sock")
VERSION = [0, 2]


def command(*args):
    return subprocess.check_output(args, text=True, timeout=20).strip()


def cli(*args, outcome="ok"):
    p = subprocess.run(
        [BIN / "skifflet", *args, "--json"],
        text=True,
        capture_output=True,
        check=False,
        timeout=20,
    )
    assert p.stdout, (args, p.stderr)
    reply = json.loads(p.stdout)
    assert reply["version"] == VERSION and reply["outcome"] == outcome, (args, reply)
    assert p.returncode == (0 if outcome in ("ok", "complete", "accepted") else 1)
    return reply


def until(check, timeout=5):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if check():
            return
        time.sleep(0.06)
    raise TimeoutError("expected observation missing")


def start():
    settings = [
        "Type=exec",
        "RuntimeDirectory=skifflet-v020",
        "RuntimeDirectoryMode=0700",
        "StateDirectory=skifflet-v020",
        "StateDirectoryMode=0700",
        "UMask=0077",
        "LimitCORE=0",
        "MemoryMax=192M",
        "TasksMax=48",
        "Restart=no",
    ]
    command(
        "systemd-run",
        "--quiet",
        "--collect",
        "--unit",
        UNIT,
        *["--property=" + p for p in settings],
        BIN / "skifflet-engine",
        "controller",
    )
    until(SOCK.is_socket)
    return cli("info")["session"]


def stop():
    command("systemctl", "stop", UNIT)
    until(lambda: not SOCK.exists())


def frame(conn, obj):
    data = json.dumps(obj).encode() if isinstance(obj, dict) else obj
    conn.sendall(len(data).to_bytes(4, "big") + data)
    with conn.makefile("rb") as stream:
        length = int.from_bytes(stream.read(4), "big")
        assert 0 < length <= 65536
        return json.loads(stream.read(length))


def negative_cases():
    for bad in (
        None,
        (
            b'{"version":[0,2],"operation":{"op":"run","image":"alpine",'
            b'"image":"hello-world","request":"dup"}}'
        ),
        {
            "version": [9, 9],
            "operation": {"op": "run", "image": "alpine", "request": "bad"},
        },
        {
            "version": VERSION,
            "operation": {
                "op": "run",
                "image": "alpine",
                "request": "bad",
                "mount": "/",
            },
        },
    ):
        with socket.socket(socket.AF_UNIX) as sock:
            sock.settimeout(3)
            sock.connect(str(SOCK))
            if bad is None:
                assert frame(sock, {"versions": [[9, 9]]})["outcome"] == "unsupported"
            else:
                assert frame(sock, {"versions": [VERSION]})["version"] == VERSION
                assert frame(sock, bad)["outcome"] == "rejected"
    cli("run", "alpine:latest", "--request", "tag", outcome="rejected")
    cli("run", "alpine", "--request", "shell", "--", "sh", outcome="rejected")
    cli("run", "hello-world", "--request", "..", outcome="rejected")
    assert not cli("ps")["items"]


def run(image, key, *args, outcome="accepted"):
    return cli("run", image, "--request", key, *args, outcome=outcome)


def finish(receipt, pin, expected):
    token = receipt["invocation"]
    result = cli("wait", token, outcome="complete")
    assert result["result"]["code"] == 0 and result["result"]["source"] == "main", (
        result
    )
    assert result["instance"] and result["revision"] == pin
    limits = json.loads((STATE / token / "verified-limits").read_text())
    assert limits == {
        "cpu.max": "50000 100000",
        "memory.max": "67108864",
        "pids.max": "32",
    }
    if expected:
        until(lambda: expected in cli("logs", token)["lines"])
    cli("rm", token, "--request", "rm-" + receipt["key"], outcome="accepted")
    until(lambda: cli("inspect", token, outcome="complete")["clean"])
    assert not list((STATE / token / "runtime").iterdir())
    assert not (
        Path("/sys/fs/cgroup/skifflet.slice") / f"skifflet-{token}.service"
    ).exists()
    print(receipt["key"], "exit 0, verified limits, cleanup and output", flush=True)


def live(receipt):
    token = receipt["invocation"]
    until(
        lambda: any(
            x["invocation"] == token and x["phase"] == "running"
            for x in cli("ps")["items"]
        )
    )
    info = cli("inspect", token)
    pid = command(
        "systemctl",
        "show",
        "skifflet-" + token + ".service",
        "-p",
        "MainPID",
        "--value",
    )
    proc = Path("/proc") / pid
    status = dict(
        line.split(":", 1) for line in (proc / "status").read_text().splitlines()
    )
    assert status["Uid"].split() == ["65532"] * 4 and int(status["CapEff"], 16) == 0
    assert status["NoNewPrivs"].strip() == "1" and status["Seccomp"].strip() == "2"
    assert os.readlink(proc / "ns/net") != os.readlink("/proc/1/ns/net")
    assert {
        line.split(":")[0].strip()
        for line in (proc / "net/dev").read_text().splitlines()[2:]
    } <= {"lo"}
    (root,) = (
        line.split()
        for line in (proc / "mountinfo").read_text().splitlines()
        if line.split()[4] == "/"
    )
    assert "ro" in root[5].split(",")
    return pid, info["instance"]


def disconnect():
    # Complete negotiation, submit a start and abandon its reply. Observe admission
    # independently before retrying the original key.
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(3)
        sock.connect(str(SOCK))
        assert frame(sock, {"versions": [VERSION]})["version"] == VERSION
        data = json.dumps(
            {
                "version": VERSION,
                "operation": {"op": "run", "image": "alpine", "request": "release"},
            }
        ).encode()
        sock.sendall(len(data).to_bytes(4, "big") + data)
    with sqlite3.connect(f"file:{STATE}/ledger.db?mode=ro", uri=True) as db:
        sql = "select id from receipts where name='alpine' and key='release'"
        until(lambda: db.execute(sql).fetchone())
        return db.execute(sql).fetchone()[0]


def stop_workload():
    receipt = run("alpine", "last", "--", "sleep", "8")
    live(receipt)
    invocation = receipt["invocation"]
    cli("stop", invocation, "--request", "stop-last", outcome="accepted")
    result = cli("wait", invocation, outcome="complete")
    assert result["stop_requested"] and result["result"]["source"] == "main"
    assert result["result"]["kind"] == "killed" and result["result"]["code"] is None, (
        result
    )
    if result["result"]["status"] == "KILL":
        assert result["result"]["service"] == "timeout"
    print("Observed stop", result["result"]["status"], flush=True)
    cli("rm", invocation, "--request", "rm-last", outcome="accepted")
    until(lambda: cli("inspect", invocation, outcome="complete")["clean"])


def main():
    assert __debug__ and os.getuid() == 0
    assert command("systemd-detect-virt", "--vm")
    assert (
        os.uname().machine == "x86_64"
        and Path("/proc/1/comm").read_text().strip() == "systemd"
    )
    assert command("stat", "-fc", "%T", "/sys/fs/cgroup") == "cgroup2fs"
    assert len(Path("/proc/swaps").read_text().splitlines()) == 1
    assert BIN.stat().st_dev == STATE.parent.stat().st_dev
    assert not STATE.exists() and not SOCK.exists(), "use fresh preview state"
    assert not command(
        "systemctl", "list-units", "--no-legend", "skifflet*.service", "s8d*.timer"
    )
    session = start()
    try:
        pins = {i["image"]: i["digest"] for i in cli("images")["items"]}
        assert set(pins) == {"hello-world", "alpine"}
        assert (SOCK.parent.stat().st_mode & 0o777) == 0o700
        assert SOCK.stat().st_mode & 0o077 == 0
        negative_cases()
        print("Negotiation and seven rejection cases passed", flush=True)
        sleeping = run("alpine", "sleep", "--", "sleep", "8")
        before = live(sleeping)
        run("alpine", "sleep", "--", "id", "-u", outcome="conflict")
        run("alpine", "other", outcome="conflict")
        hello = run("hello-world", "hello")
        finish(hello, pins["hello-world"], "Hello from Docker!")
        stop()
        assert start() == session
        assert live(sleeping) == before
        assert run("alpine", "sleep", "--", "sleep", "8") == sleeping
        print("Same live PID and Instance after controller restart", flush=True)
        finish(sleeping, pins["alpine"], None)
        finish(run("alpine", "uid", "--", "id", "-u"), pins["alpine"], "65532")
        original = disconnect()
        release = run("alpine", "release")
        assert release["invocation"] == original
        finish(release, pins["alpine"], "3.23.8")
        stop_workload()
        assert run("hello-world", "hello") == hello
        assert run("alpine", "release") == release
        assert not cli("ps")["items"]
    finally:
        if SOCK.exists():
            stop()
    db = sqlite3.connect(f"file:{STATE}/ledger.db?mode=ro", uri=True)
    assert db.execute("pragma integrity_check").fetchone() == ("ok",)
    assert db.execute("select count(*),sum(resolved) from attempts").fetchone() == (
        5,
        5,
    )
    assert all(
        json.loads(row[0])["clean"]
        for row in db.execute("select progress from attempts")
    )
    assert db.execute("select count(*) from receipts").fetchone() == (11,)
    until(
        lambda: (
            not command(
                "systemctl",
                "list-units",
                "--no-legend",
                "skifflet*.service",
                "s8d*.timer",
                "s8d*.service",
            )
        )
    )
    print("Five attempts, eleven receipts, no remaining units")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions required")
    main()
