"""ADR 0045 generic OCI checks. Only run in a fresh, disposable amd64 guest."""

import hashlib
import json
import os
import sqlite3
import subprocess
import tempfile
import time
from pathlib import Path

BIN = Path("/opt/skifflet-v070")
STATE = Path("/var/lib/skifflet-v070")
UNIT = "skifflet-v070.service"
SOCK = Path("/run/skifflet-v070/api.sock")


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
    end = time.monotonic() + 15
    while time.monotonic() < end:
        if check():
            return
        time.sleep(0.06)
    raise TimeoutError("Expected observation missing")


def start():
    props = [
        "Type=exec",
        "RuntimeDirectory=skifflet-v070",
        "RuntimeDirectoryMode=0700",
        "StateDirectory=skifflet-v070",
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


def output(*args):
    return subprocess.check_output(args, text=True, timeout=5).strip()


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


def run(image, key, *args, outcome="accepted"):
    return cli("run", image, "--request", key, *args, outcome=outcome)


def live(receipt):
    token = receipt["invocation"]
    until(
        lambda: any(
            x["invocation"] == token and x["phase"] == "running"
            for x in cli("ps")["items"]
        )
    )
    info = cli("inspect", token)
    pid = output(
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
    assert info["phase"] == "running"
    mounts = (proc / "mountinfo").read_text().splitlines()
    (root,) = [line.split()[5] for line in mounts if line.split()[4] == "/"]
    assert "ro" in root.split(",")
    return (proc / "ns/net").stat().st_ino


def finish(receipt, expected=None, code=0):
    token = receipt["invocation"]
    result = cli("wait", token, outcome="complete")
    assert result["result"]["code"] == code and result["result"]["source"] == "main", (
        result
    )
    assert result["revision"] == receipt["workload"].split("@")[1]
    assert result["instance"] and result["main_process"] == "application"
    assert json.loads((STATE / token / "verified-limits").read_text()) == {
        "cpu.max": "50000 100000",
        "memory.max": "67108864",
        "pids.max": "32",
    }
    if expected is not None:
        until(lambda: expected in cli("logs", token)["lines"])
    cli("rm", token, "--request", "rm-" + receipt["key"], outcome="accepted")
    until(lambda: cli("inspect", token, outcome="complete")["clean"])
    assert not list((STATE / token / "runtime").iterdir())
    print(receipt["key"], "exit", code, "verified")
    return result


def corruption(ref):
    # Substitute one corrupt copy in the dedicated offline staging set.
    # The original is never opened for writing.
    root = BIN / "blobs"
    m = json.loads((root / ref.split(":")[1]).read_bytes())
    path = root / m["layers"][-1]["digest"][7:]
    original = path.read_bytes()
    assert hashlib.sha256(original).hexdigest() == path.name
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        saved = Path(tmp) / "original"
        path.rename(saved)
        try:
            with path.open("xb") as f:
                f.write(bytes([original[0] ^ 1]) + original[1:])
            path.chmod(0o444)
            cli("pull", ref, outcome="unavailable")
            cli("image", "inspect", ref, outcome="rejected")
        finally:
            saved.replace(path)
    assert not list((STATE / "images").glob(".pull-*"))
    print("Corrupt layer refused without publication")


def exercise():
    cases = json.loads((BIN / "cases.json").read_text())
    busy = cases["busybox"]
    alpine = cases["alpine"]
    layered = cases["layered"]
    assert not cli("images")["items"]
    cli("pull", "oci@sha256:" + "0" * 64, outcome="rejected")
    run(layered, "absent", outcome="rejected")
    corruption(layered)
    for name, ref in cases.items():
        assert not cli("pull", ref)["cached"]
        assert cli("pull", ref)["cached"]
        view = cli("image", "inspect", ref)
        assert view["digest"] == ref.split("@")[1] and view["tag"] is None
        assert len(view["layers"]) == (2 if name == "layered" else 1)
        print(name, "descriptor chain and cache verified")
    assert {i["image"] for i in cli("images")["items"]} == set(cases.values())
    run(busy, "shell", "--", "sh", outcome="rejected")
    run(busy, "default", outcome="rejected")
    run(alpine, "volume", "--volume", "x:/data", "--", "write", outcome="rejected")
    assert not cli("ps", "-a")["items"]
    echo = run(busy, "applet", "--", "echo", "generic busybox")
    finish(echo, "generic busybox")
    finish(run(busy, "uid", "--", "id", "-u"), "65532")
    finish(run(alpine, "symlink", "--", "id", "-u"), "65532")
    default = run(layered, "defaults")
    assert run(layered, "defaults") == default
    run(layered, "defaults", "--", "env", outcome="conflict")
    result = finish(default, "created after compilation")
    assert result["oci"]["args"] == ["/bin/busybox", "cat", "message"]
    assert result["oci"]["cwd"] == "/work"
    pwd = finish(run(layered, "cwd", "--", "pwd"), "/work")
    assert pwd["oci"]["args"] == ["/bin/busybox", "pwd"]
    env = run(layered, "env", "--", "env")
    finish(env, "TRIAL=layered")
    assert set(cli("logs", env["invocation"])["lines"]) == {
        "PATH=/bin",
        "TRIAL=layered",
    }
    finish(run(layered, "nonzero", "--", "false"), code=1)
    a = run(busy, "first", "--", "sleep", "5")
    b = run(layered, "second", "--", "sleep", "5")
    assert live(a) != live(b)
    run(alpine, "third", "--", "id", "-u", outcome="conflict")
    cli("rmi", busy, outcome="conflict")
    cli("rmi", layered, outcome="conflict")
    finish(a)
    finish(b)
    for ref in cases.values():
        assert cli("rmi", ref)["removed"]
    assert not cli("images")["items"]
    assert run(layered, "defaults") == default
    run(layered, "retired", outcome="rejected")
    assert (
        cli("inspect", default["invocation"], outcome="complete")["oci"]
        == result["oci"]
    )
    print("Concurrency limit, retirement, historical replay and inspection verified")


def main():
    check_guest()
    idle()
    assert not STATE.exists()
    before = snapshot()
    session = start()
    try:
        assert "oci-digest" in session["capabilities"]
        exercise()
    finally:
        if SOCK.exists():
            try:
                for item in cli("ps")["items"]:
                    token = item["invocation"]
                    cli("wait", token, outcome="complete")
                    cli(
                        "rm", token, "--request", "cleanup-" + token, outcome="accepted"
                    )
                    until(
                        lambda token=token: cli("inspect", token, outcome="complete")[
                            "clean"
                        ]
                    )
            finally:
                stop()
    check_guest()
    idle()
    assert snapshot() == before
    assert not list((STATE / "images").iterdir())
    assert not list(STATE.glob("*/runtime/*"))
    assert not list(Path("/sys/fs/cgroup/skifflet.slice").glob("skifflet-*.service"))
    with sqlite3.connect(f"file:{STATE}/ledger.db?mode=ro", uri=True) as conn:
        assert conn.execute("pragma integrity_check").fetchone() == ("ok",)
        rows = conn.execute("select resolved,progress from attempts").fetchall()
        assert len(rows) == 9 and all(r and json.loads(p)["clean"] for r, p in rows)
        print("Nine attempts resolved and clean, no network drift")


if __name__ == "__main__":
    main()
