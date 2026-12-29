"""Exercise the reviewed storage jobs after the registry trial."""

import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from volumes import (
    BIN,
    SOCK,
    STATE,
    audit,
    cli,
    remove,
    start,
    stop,
    until,
    volume,
)

INPUT = Path("/srv/skifflet-v030/input")
MARKER = INPUT / "marker"
RELEASE = b"3.23.8\n"
VOLUME = ("--volume", "sample:/data")
READ_ONLY = ("--volume", "sample:/data:ro")
BIND = ("--bind", "input:/input:ro")
SCRATCH = ("--writable-root",)
COPY = ("cp", "/etc/alpine-release")
PIN = json.loads((BIN / "images.json").read_text())["alpine"]
CACHE = STATE / "images" / PIN["manifest"] / "rootfs"


def run(key, args, *cmd, outcome="accepted"):
    return cli(
        "run", "alpine", "--request", key, *args, "--", *cmd, outcome=outcome
    ).get("invocation")


def clean(token):
    cli("rm", token, "--request", "rm-" + token, outcome="accepted")
    until(lambda: cli("inspect", token, outcome="complete")["clean"])
    assert not list((STATE / token / "runtime").iterdir())
    assert not (
        Path("/sys/fs/cgroup/skifflet.slice") / f"skifflet-{token}.service"
    ).exists()


def finish(token, code=0, output=None):
    reply = cli("wait", token, outcome="complete")
    actual = reply["result"]
    print(token[:6], actual, cli("logs", token)["lines"], flush=True)
    assert (
        actual["source"] == "main"
        and actual["kind"] == "exited"
        and actual["code"] == code
    )
    assert reply["revision"] == "sha256:" + PIN["manifest"]
    assert json.loads((STATE / token / "verified-limits").read_text()) == {
        "cpu.max": "50000 100000",
        "memory.max": "67108864",
        "pids.max": "32",
    }
    if output:
        until(lambda: any(output in line for line in cli("logs", token)["lines"]))
    return reply


def live(key, args, target, access, obj=None):
    token = run(key, args, "sleep", "8")
    until(
        lambda: any(
            x["invocation"] == token and x["phase"] == "running"
            for x in cli("ps")["items"]
        )
    )
    pid = subprocess.check_output(
        ["systemctl", "show", f"skifflet-{token}.service", "-p", "MainPID", "--value"],
        text=True,
    ).strip()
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
    for ns in ("net", "mnt"):
        assert os.readlink(proc / "ns" / ns) != os.readlink(Path("/proc/1/ns") / ns)
    assert {
        line.split(":")[0].strip()
        for line in (proc / "net/dev").read_text().splitlines()[2:]
    } <= {"lo"}
    mounts = {
        line.split()[4]: set(line.split()[5].split(","))
        for line in (proc / "mountinfo").read_text().splitlines()
    }
    if target == "/":
        assert "rw" in mounts["/"]
    else:
        assert (
            "ro" in mounts["/"]
            and {access, "nodev", "nosuid", "noexec"} <= mounts[target]
        ), mounts
    if obj:
        remove(obj, "conflict")
    cli("stop", token, "--request", "stop-" + key, outcome="accepted")
    assert finish(token)["stop_requested"]
    clean(token)


def named(session):
    obj = volume("create", "sample")
    other = volume("create", "other")
    data = STATE / "volumes" / obj["id"]
    assert not list(data.iterdir())
    live("live-rw", VOLUME, "/data", "rw", obj)
    write = run("write", VOLUME, *COPY, "/data/release")
    assert finish(write)["storage"]["id"] == obj["id"]
    assert (data / "release").read_bytes() == RELEASE
    remove(obj, "conflict")
    stop()
    assert start() == session
    remove(obj, "conflict")
    assert run("write", VOLUME, *COPY, "/data/release") == write
    run("write", READ_ONLY, "cat", "/data/release", outcome="conflict")
    clean(write)
    stop()
    assert start() == session
    read = run("read", READ_ONLY, "cat", "/data/release")
    assert finish(read, output="3.23.8")["storage"]["readonly"]
    clean(read)
    live("live-ro", READ_ONLY, "/data", "ro", obj)
    denied = run("denied", READ_ONLY, *COPY, "/data/probe")
    finish(denied, 1, "Read-only file system")
    clean(denied)
    assert (data / "release").read_bytes() == RELEASE
    foreign = data / "foreign"
    foreign.symlink_to(MARKER)
    try:
        remove(obj, "unavailable")
        assert foreign.is_symlink() and (data / "release").read_bytes() == RELEASE
    finally:
        foreign.unlink()
    remove(obj)
    assert not data.exists()
    replacement = volume("create", "sample")
    remove(obj, "conflict")
    assert run("write", VOLUME, *COPY, "/data/release") == write
    assert cli("inspect", write, outcome="complete")["storage"]["id"] == obj["id"]
    assert not list((STATE / "volumes" / replacement["id"]).iterdir())
    assert volume("inspect", "other") == other
    remove(replacement)
    remove(other)
    print(
        "Volume persistence, live and stopped references, replay and exact removal passed",
        flush=True,
    )


def scratch():
    live("live-root", SCRATCH, "/", "rw")
    write = run("scratch", SCRATCH, *COPY, "/work/release")
    assert finish(write)["storage"]["type"] == "writable-root"
    root = STATE / write / "bundle/rootfs"
    assert (root / "work/release").read_bytes() == RELEASE and not (
        CACHE / "work"
    ).exists()
    for source in CACHE.rglob("*"):
        if not source.is_symlink() and source.is_file():
            dest = root / source.relative_to(CACHE)
            assert not dest.samefile(source) and dest.stat().st_nlink == 1
            assert dest.read_bytes() == source.read_bytes()
    clean(write)
    assert not root.exists()
    read = run("scratch-new", SCRATCH, "cat", "/work/release")
    finish(read, 1, "No such file or directory")
    clean(read)
    assert not (STATE / read / "bundle/rootfs").exists()
    print("Private copy, discard and fresh scratch passed", flush=True)


def bind():
    before = MARKER.stat()
    assert MARKER.read_bytes() == b"skifflet-bind-v1\n"
    live("live-input", BIND, "/input", "ro")
    read = run("marker", BIND, "cat", "/input/marker")
    assert finish(read, output="skifflet-bind-v1")["storage"] == {
        "type": "bind",
        "target": "/input",
        "readonly": True,
    }
    clean(read)
    write = run("no-write", BIND, *COPY, "/input/probe")
    finish(write, 1, "Read-only file system")
    clean(write)
    assert not os.path.lexists(INPUT / "probe")
    saved = INPUT.with_name("saved")
    assert not os.path.lexists(saved)
    INPUT.rename(saved)
    try:
        INPUT.symlink_to(saved)
        try:
            run("substituted", BIND, "cat", "/input/marker", outcome="unavailable")
        finally:
            INPUT.unlink()
        # A real replacement directory containing identical bytes is still foreign.
        INPUT.mkdir(mode=0o755)
        try:
            MARKER.write_bytes((saved / "marker").read_bytes())
            MARKER.chmod(0o444)
            INPUT.chmod(0o555)
            run("replacement", BIND, "cat", "/input/marker", outcome="unavailable")
        finally:
            MARKER.unlink(missing_ok=True)
            INPUT.rmdir()
    finally:
        saved.rename(INPUT)
    assert (
        MARKER.read_bytes() == b"skifflet-bind-v1\n"
        and MARKER.stat().st_ino == before.st_ino
        and MARKER.stat().st_mtime_ns == before.st_mtime_ns
    )
    print("Read-only input and substitution checks passed", flush=True)


def audit_guest():
    audit()
    assert not any(
        "skifflet-v030" in line
        for line in Path("/proc/1/mountinfo").read_text().splitlines()
    )
    assert not any(Path("/sys/fs/cgroup/skifflet.slice").glob("skifflet-*.service"))
    for proc in Path("/proc").glob("[0-9]*"):
        try:
            assert proc.stat().st_uid not in (65531, 65532)
        except FileNotFoundError:
            continue


def main():
    audit_guest()
    with sqlite3.connect(f"file:{STATE}/ledger.db?mode=ro", uri=True) as db:
        assert db.execute("SELECT count(*) FROM attempts").fetchone() == (0,)
    session = start()
    try:
        assert cli("pull", "alpine")["digest"] == "sha256:" + PIN["manifest"]
        image = cli("image", "inspect", "alpine")
        assert image["tree"] == PIN["tree"]
        for spec in ("input:/input:rw", "/tmp:/input:ro"):
            run("invalid", ("--bind", spec), "cat", "/input/marker", outcome="rejected")
        run(
            "invalid",
            ("--volume", "../bad:/data"),
            "cat",
            "/data/release",
            outcome="rejected",
        )
        run("missing", VOLUME, "cat", "/data/release", outcome="rejected")
        named(session)
        scratch()
        bind()
        ordinary = run("ordinary", (), "id", "-u")
        assert "storage" not in finish(ordinary, output="65532")
        clean(ordinary)
        assert cli("image", "inspect", "alpine") == image
        assert not cli("ps")["items"]
    finally:
        if SOCK.exists():
            stop()
    audit_guest()
    with sqlite3.connect(f"file:{STATE}/ledger.db?mode=ro", uri=True) as db:
        assert db.execute("SELECT count(*) FROM receipts").fetchone() == (28,)
        rows = db.execute("SELECT resolved,progress FROM attempts").fetchall()
        assert len(rows) == 12 and all(
            done and json.loads(p)["clean"] for done, p in rows
        )
        print(
            len(rows),
            "clean attempts, intact cache, ledger and operator input, no remaining volumes or units",
        )


if __name__ == "__main__":
    main()
