"""Local-volume checks. Only run in a fresh, disposable amd64 guest."""

import json
import os
import sqlite3
import subprocess
import time
from pathlib import Path

BIN = Path("/opt/skifflet-v030")
STATE = Path("/var/lib/skifflet-v030")
UNIT = "skifflet-v030.service"
SOCK = Path("/run/skifflet-v030/api.sock")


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
        "RuntimeDirectory=skifflet-v030",
        "RuntimeDirectoryMode=0700",
        "StateDirectory=skifflet-v030",
        "StateDirectoryMode=0700",
        "UMask=0077",
        "LimitCORE=0",
        "MemoryMax=192M",
        "TasksMax=48",
        "Restart=no",
        "IPAddressDeny=any",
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


def volume(op, *args, **kwargs):
    return cli("volume", op, *args, **kwargs)


def remove(obj, outcome="ok"):
    return volume("rm", obj["name"], "--id", obj["id"], outcome=outcome)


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


def audit():
    check_guest()
    with sqlite3.connect(f"file:{STATE}/ledger.db?mode=ro", uri=True) as db:
        assert db.execute("pragma integrity_check").fetchone() == ("ok",)
        assert db.execute("select count(*) from volumes").fetchone() == (0,)
    assert not list((STATE / "volumes").iterdir())


def main():
    check_guest()
    assert not STATE.exists(), "use fresh preview state"
    session = start()
    try:
        assert not volume("ls")["items"]
        for bad in ("../outside", "data/subdir", "_bad", "x" * 64):
            volume("create", bad, outcome="rejected")
        first = volume("create", "counter_data")
        assert first == volume("create", "counter_data")
        second = volume("create", "other_data")
        path = STATE / "volumes" / first["id"]
        assert path.stat().st_uid == 65532 and not list(path.iterdir())
        saved = STATE / "saved-volume"
        assert not saved.exists()
        path.rename(saved)
        try:
            path.symlink_to(STATE / "volumes" / second["id"])
            try:
                remove(first, "unavailable")
            finally:
                path.unlink()
            path.mkdir()
            try:
                os.chown(path, 65532, 65532)
                path.chmod(0o700)
                volume("inspect", "counter_data", outcome="unavailable")
            finally:
                path.rmdir()
        finally:
            saved.rename(path)
        stop()
        assert start() == session
        assert volume("inspect", "counter_data") == first
        assert [v["name"] for v in volume("ls")["items"]] == [
            "counter_data",
            "other_data",
        ]
        remove(first)
        new = volume("create", "counter_data")
        assert first["id"] != new["id"]
        remove(first, "conflict")
        assert volume("inspect", "counter_data") == new
        remove(new)
        assert volume("inspect", "other_data") == second
        remove(second)
        assert not volume("ls")["items"]
    finally:
        if SOCK.exists():
            stop()
    audit()
    print(
        "Replayed create, refused symlink, inode drift and stale ID, preserved unrelated object, empty registry after cleanup"
    )


if __name__ == "__main__":
    main()
