"""Destructive only to this fresh, manually selected lab session. Run in a disposable VM."""

import json
import os
import socket
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

BIN = Path("/opt/skifflet-v020d4")
STATE = Path("/var/lib/skifflet-v020d4")
UNIT = "skifflet-v020d4.service"
SOCK = Path("/run/skifflet-v020d4/api.sock")
VERSION = [0, 2]


def command(*args):
    return subprocess.check_output(args, text=True, timeout=20).strip()


def cli(*args, outcome="ok"):
    p = subprocess.run(
        [BIN / "skifflet", *args, "--json"],
        text=True,
        capture_output=True,
        check=False,
        timeout=105 if args[0] == "pull" else 20,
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
        "RuntimeDirectory=skifflet-v020d4",
        "RuntimeDirectoryMode=0700",
        "StateDirectory=skifflet-v020d4",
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
        "--setenv=SKIFFLET_OFFLINE=1",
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


def operation(**op):
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(3)
        sock.connect(str(SOCK))
        assert frame(sock, {"versions": [VERSION]})["version"] == VERSION
        return frame(sock, {"version": VERSION, "operation": op})


def pulls():
    assert not cli("images")["items"] and not cli("ps")["items"]
    assert "pull" in run("alpine", "missing", outcome="rejected")["reason"]
    cli("pull", "alpine:latest", outcome="rejected")
    cli("pull", "alpine@sha256:" + "0" * 64, outcome="rejected")
    assert not cli("images")["items"]
    assert cli("pull", "hello-world")["cached"] is False
    first = operation(op="pull", image="alpine")
    assert first["outcome"] == "pending"
    assert operation(op="pull", image="alpine") == first
    cli("rmi", "alpine", outcome="conflict")
    cli("pull", "alpine:3.23", outcome="conflict")
    assert not cli("ps")["items"]
    assert (
        operation(op="pullstatus", image="alpine", pull="wrong")["outcome"] == "unknown"
    )
    assert cli("pull", "alpine")["digest"] == first["digest"]
    assert (
        operation(op="pullstatus", image="alpine", pull=first["pull"])["cached"]
        is False
    )
    run("alpine:3.23", "unbound", outcome="rejected")
    cli("rmi", "alpine:3.23", outcome="rejected")
    assert cli("pull", "alpine:3.23")["cached"] is True
    assert cli("pull", "hello-world:latest")["cached"] is True
    layered = cli("pull", "bash:5.3")
    assert layered["tag"] == "bash:5.3" and layered["cached"] is False
    view = cli("image", "inspect", "bash:5.3")
    assert view["digest"] == layered["digest"] and not view["referenced"]
    assert view["compressed_layer_bytes"] == 6826703
    assert [layer["compressed_bytes"] for layer in view["layers"]] == [
        3873817,
        2952553,
        333,
    ]
    assert cli("rmi", "bash@" + layered["digest"])["removed"]
    assert cli("pull", "bash:5.3") == layered
    pins = json.loads((BIN / "images.json").read_text())
    assert {i["tag"] for i in cli("images")["items"]} == {
        k + ":" + v["tag"] for k, v in pins.items()
    }
    assert {i["image"]: i["digest"] for i in cli("images")["items"]} == {
        k: "sha256:" + v["manifest"] for k, v in pins.items()
    }
    assert not list((STATE / "images").glob(".pull-*"))
    print(
        "Empty store, refusal, three tag bindings, duplicate coalescing, removal and re-pull passed",
        flush=True,
    )


def cache_checks(pins):
    for name, digest in pins.items():
        assert cli("pull", f"{name}@{digest}")["cached"] is True
    images = STATE / "images"
    partial = images / ".pull-incomplete"
    partial.mkdir()
    try:
        assert len(cli("images")["items"]) == 3
    finally:
        partial.rmdir()
    key = pins["alpine"].removeprefix("sha256:")
    manifest = images / key / key
    saved = STATE / "saved-manifest"
    assert not saved.exists()
    manifest.rename(saved)
    try:
        manifest.write_bytes(b"x" * saved.stat().st_size)
        manifest.chmod(0o400)
        cli("pull", "alpine", outcome="unavailable")
        cli("images", outcome="unavailable")
        run("alpine", "drift", outcome="unavailable")
    finally:
        saved.replace(manifest)
    assert cli("pull", "alpine")["cached"] is True
    # Deny a refresh offline, while retaining the explicitly cached resolution.
    cli("pull", "bash:5.3", outcome="unavailable")
    assert cli("pull", "bash")["tag"] == "bash:5.3"
    key = pins["bash"].removeprefix("sha256:")
    manifest = json.loads((images / key / key).read_bytes())
    assert len(manifest["layers"]) == 3
    last = images / key / manifest["layers"][-1]["digest"][7:]
    last.rename(saved)
    try:
        last.write_bytes(b"x" * saved.stat().st_size)
        last.chmod(0o400)
        cli("images", outcome="unavailable")
        cli("rmi", "bash", outcome="unavailable")
        cli("image", "inspect", "bash", outcome="unavailable")
        run("bash:5.3", "drift-layer", outcome="unavailable")
    finally:
        saved.replace(last)
    print(
        "Offline reuse, incomplete staging and manifest drift checks passed", flush=True
    )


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


def finish(receipt, pin, expected, main_process="application"):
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
    assert result["main_process"] == main_process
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
    assert (
        info["main_process"] == "namespace-init" and status["NSpid"].split()[-1] == "1"
    )
    assert Path(os.readlink(proc / "exe")).name == "skifflet-init"
    children = proc / "task" / pid / "children"
    until(lambda: children.read_text().strip())
    (child,) = children.read_text().split()
    sub = Path("/proc") / child
    until(
        lambda: (
            (sub / "cmdline").read_bytes().split(b"\0")[:3]
            == [b"busybox", b"sleep", b"8"]
        )
    )
    fields = dict(
        line.split(":", 1) for line in (sub / "status").read_text().splitlines()
    )
    assert fields["NSpid"].split()[-1] == "2" and fields["Uid"] == status["Uid"]
    for k in ("NoNewPrivs", "Seccomp", "CapEff"):
        assert fields[k] == status[k]
    assert (proc / "cgroup").read_bytes() == (sub / "cgroup").read_bytes()
    return pid, info["instance"], child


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


def stop_workload(number, pin):
    key = f"early-{number}"
    receipt = run("alpine", key, "--", "sleep", "8")
    parent, _, child = live(receipt)
    invocation = receipt["invocation"]
    cli("stop", invocation, "--request", "stop-" + key, outcome="accepted")
    result = cli("wait", invocation, outcome="complete")
    assert result["stop_requested"] and result["main_process"] == "namespace-init"
    assert result["result"] == {
        "kind": "exited",
        "code": 0,
        "status": "0",
        "service": "success",
        "source": "main",
    }, result
    assert "disposition=caught" in (STATE / invocation / "stop").read_text()
    markers = ["skifflet-init forwarded signal=15", "skifflet-init reaped signal=15"]
    until(lambda: cli("logs", invocation)["lines"] == markers)
    assert not any((Path("/proc") / p).exists() for p in (parent, child))
    print(key, "forwarded TERM, reaped signal 15, init exited 0", flush=True)
    finish(receipt, pin, markers[-1], "namespace-init")


def preflight():
    assert __debug__ and os.getuid() == 0
    assert command("systemd-detect-virt", "--vm")
    assert (
        os.uname().machine == "x86_64"
        and Path("/proc/1/comm").read_text().strip() == "systemd"
    )
    assert command("stat", "-fc", "%T", "/sys/fs/cgroup") == "cgroup2fs"
    assert len(Path("/proc/swaps").read_text().splitlines()) == 1
    db = sqlite3.connect(f"file:{STATE}/ledger.db?mode=ro", uri=True)
    assert db.execute("select count(*) from attempts").fetchone() == (0,), (
        "use fresh preview state"
    )
    db.close()


def layered_image(pins):
    receipt = run("bash:5.3", "layers")
    token = receipt["invocation"]
    result = cli("wait", token, outcome="complete")
    assert result["result"]["code"] == 0, result
    cli("rmi", "bash:5.3", outcome="conflict")
    assert cli("image", "inspect", "bash")["referenced"]
    expected = [
        "969db38cec39234976bc9534050e775072dbbea72485690a61eca63fe4983d39  /etc/alpine-release",
        "00630b24cd2d1a3f07fe473aff182b42a3796f01c7c95e91f52e33efe5ec003f  /usr/local/bin/bash",
        "482c875ee19347694b2745ea9cfdf4cc8e8e331e2c0f2593199aebcc5b3501bd  /usr/local/bin/docker-entrypoint.sh",
    ]
    until(lambda: cli("logs", token)["lines"] == expected)
    finish(receipt, pins["bash"], expected[0])
    assert not cli("image", "inspect", "bash:5.3")["referenced"]
    assert cli("rmi", "bash:5.3")["removed"]
    cli("image", "inspect", "bash:5.3", outcome="rejected")
    cli("rmi", "bash", outcome="rejected")
    run("bash:5.3", "absent", outcome="rejected")
    assert run("bash:5.3", "layers") == receipt
    assert {i["image"] for i in cli("images")["items"]} == {"alpine", "hello-world"}
    assert not list((STATE / "images").glob(".retired-*"))
    print(
        "Verified all three layer files, stopped lease, cleanup, retirement and replay",
        flush=True,
    )


def main():
    assert not SOCK.exists()
    assert not command(
        "systemctl", "list-units", "--no-legend", "skifflet*.service", "s8d*.timer"
    )
    session = start()
    try:
        pins = {i["image"]: i["digest"] for i in cli("images")["items"]}
        assert set(pins) == {"hello-world", "alpine", "bash"}
        assert (SOCK.parent.stat().st_mode & 0o777) == 0o700
        assert SOCK.stat().st_mode & 0o077 == 0
        cache_checks(pins)
        negative_cases()
        layered_image(pins)
        print("Negotiation and seven rejection cases passed", flush=True)
        sleeping = run("alpine", "sleep", "--", "sleep", "8")
        before = live(sleeping)
        cli("rmi", "alpine:3.23", outcome="conflict")
        run("alpine", "sleep", "--", "id", "-u", outcome="conflict")
        run("alpine", "other", outcome="conflict")
        hello = run("hello-world", "hello")
        finish(hello, pins["hello-world"], "Hello from Docker!")
        stop()
        assert start() == session
        assert live(sleeping) == before
        assert cli("image", "inspect", "alpine")["referenced"]
        page = operation(op="history", limit=2)
        assert page["next"] == sleeping["invocation"] and len(page["items"]) == 2
        cli("rmi", "alpine", outcome="conflict")
        assert {i["image"] for i in cli("images")["items"]} == {"alpine", "hello-world"}
        assert run("alpine", "sleep", "--", "sleep", "8") == sleeping
        print("Same live PID and Instance after controller restart", flush=True)
        finish(
            sleeping, pins["alpine"], "skifflet-init reaped exit=0", "namespace-init"
        )
        finish(run("alpine", "uid", "--", "id", "-u"), pins["alpine"], "65532")
        original = disconnect()
        release = run("alpine", "release")
        assert release["invocation"] == original
        finish(release, pins["alpine"], "3.23.8")
        for n in range(3):
            stop_workload(n, pins["alpine"])
        assert run("hello-world", "hello") == hello
        assert run("alpine", "release") == release
        assert not cli("ps")["items"]
        full = cli("ps", "-a")
        assert len(full["items"]) == 8 and all(i["clean"] for i in full["items"])
        assert full["next"] is None
        assert cli("ps", "-a", "--before", page["next"])["items"] == full["items"][-1:]
        for bad in [{"limit": 0}, {"limit": 33}, {"limit": 3, "before": "0" * 32}]:
            assert operation(op="history", **bad)["outcome"] == "rejected"
        print(
            "Verified ordered image metadata and history pagination across new attempts",
            flush=True,
        )
    finally:
        if SOCK.exists():
            stop()
    db = sqlite3.connect(f"file:{STATE}/ledger.db?mode=ro", uri=True)
    assert db.execute("pragma integrity_check").fetchone() == ("ok",)
    assert db.execute("select count(*),sum(resolved) from attempts").fetchone() == (
        8,
        8,
    )
    assert all(
        json.loads(row[0])["clean"]
        for row in db.execute("select progress from attempts")
    )
    assert db.execute("select count(*) from receipts").fetchone() == (19,)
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
    print("Eight attempts, nineteen receipts, no remaining units")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions required")
    preflight()
    if sys.argv[1:] == ["--pull"]:
        pulls()
    elif len(sys.argv) == 1:
        main()
    else:
        raise SystemExit("Expected --pull or no arguments")
