"""Offline v0.24 lifecycle trial. Run as operator on a disposable Linux guest."""

import hashlib
import json
import os
import socket
import subprocess
import sys
import time
import uuid
from pathlib import Path

ROOT = Path("/opt/skifflet-v0240")
RUNTIME = "/run/skifflet-v0240-"
READER, WRITER = 65526, 65525
CACHE, QUEUE = "inventory-cache-1", "inventory-queue-1"
VOLUME = "inventory_data"
CLI_SHA256 = "be24a4c6ba82b1db4f53bc34adc778bbeae12ab3b5bdaeab7d15846c0e5976bc"


def run(*args, uid=None, reject=False):
    cmd = list(args)
    env = None
    if uid is not None:
        assert uid in (WRITER, READER)
        home = RUNTIME + ("admin" if uid == WRITER else "client")
        env = {
            "HOME": home,
            "DOCKER_CONFIG": home + "/config",
            "LC_ALL": "C",
            "PATH": "/usr/bin:/bin",
        }
        cmd = [
            "setpriv",
            f"--reuid={uid}",
            f"--regid={uid}",
            "--clear-groups",
            "--no-new-privs",
            *cmd,
        ]
    result = subprocess.run(
        cmd, check=False, capture_output=True, text=True, env=env, timeout=60
    )
    assert bool(result.returncode) == reject, (
        args[:4],
        result.returncode,
        result.stderr[:200],
        result.stdout[:160],
    )
    if reject:
        assert not result.stdout.strip()
        return result.stderr
    return result.stdout.strip()


def observe(*args, reject=False):
    return run("./docker", "--context", "skifflet", *args, uid=READER, reject=reject)


def control(*args, reject=False):
    return run(
        "./docker", "--context", "skifflet-control", *args, uid=WRITER, reject=reject
    )


def compose(action="ps", file="inventory.yaml"):
    request = [] if action == "ps" else ["--request", uuid.uuid4().hex]
    result = json.loads(
        run("./skifflet", "compose", "-f", file, action, *request, "--json")
    )
    assert result["outcome"] == "ok"
    return result


def inventory(file="inventory.yaml"):
    state = compose(file=file)
    return {row["service"]: row for row in state["items"]}


def identity(row):
    return hashlib.sha256(
        ("skifflet:container:" + row["container"]).encode()
    ).hexdigest()


def live(row):
    group = Path(
        "/sys/fs/cgroup/skifflet.slice",
        f"skifflet-{row['invocation']}.service",
        "workload",
    )
    # Check actual process birth ticks as well as the native attempt.
    procs = []
    for pid in (group / "cgroup.procs").read_text().split():
        proc = Path("/proc", pid)
        try:
            if (proc / "comm").read_text().strip() == "redis-server":
                procs.append(
                    (pid, (proc / "stat").read_text().rsplit(")", 1)[1].split()[19])
                )
        except FileNotFoundError:
            continue
    assert len(procs) == 1
    return identity(row), row["invocation"], row["live_instance"], procs[0]


def inspect(name):
    [detail] = json.loads(observe("inspect", name))
    return detail


def volume():
    assert observe("volume", "ls", "-q") == VOLUME
    return json.loads(run("./skifflet", "volume", "inspect", VOLUME, "--json"))["id"]


def permissions():
    assert not Path("/run/docker.sock").exists()
    for uid, role, context, endpoint in [
        (WRITER, "writer", "skifflet-control", "writer/api.sock"),
        (READER, "docker", "skifflet", "docker/api.sock"),
    ]:
        assert run("./docker", "context", "show", uid=uid) == "default"
        [detail] = json.loads(run("./docker", "context", "inspect", context, uid=uid))
        assert detail["Endpoints"]["docker"]["Host"] == "unix://" + RUNTIME + endpoint
        pid = run(
            "systemctl", "show", f"skifflet-v0240-{role}", "-p", "MainPID", "--value"
        )
        status = Path("/proc", pid, "status").read_text()
        assert "Uid:" + "\t" + ("\t".join([str(uid)] * 4)) in status
        assert "NoNewPrivs:\t1" in status and "CapEff:\t0000000000000000" in status
        for path in [
            "/run/skifflet-v0240/api.sock",
            "/var/lib/skifflet-v0240/ledger.db",
        ]:
            run("test", "-r", path, uid=uid, reject=True)
    for path in ["control/lifecycle.sock", "writer/api.sock"]:
        run("test", "-w", RUNTIME + path, uid=READER, reject=True)
        # Root can bypass DAC but does not have the delegated peer identity.
        with socket.socket(socket.AF_UNIX) as sock:
            sock.settimeout(3)
            sock.connect(RUNTIME + path)
            try:
                assert not sock.recv(1)
            except ConnectionResetError:
                pass
    assert "unsupported" in control("ps", reject=True)
    for action in ["start", "stop", "restart", "rm"]:
        assert "read-only" in observe(action, CACHE, reject=True)
    for args in [
        ("rm", "-f"),
        ("rm", "-v"),
        ("stop", "-t", "1"),
        ("restart", "--signal", "TERM"),
    ]:
        assert "unsupported" in control(*args, CACHE, reject=True)
    assert "conflict" in control("rm", CACHE, reject=True)
    assert "no such" in control("stop", "other-cache-1", reject=True)
    print(
        "Separate contexts, credentials, scope, live removal and unsupported options checked."
    )


def lose_reply():
    # Close only our connection after writing the entire request. Reconcile
    # through native state rather than issuing a second restart.
    run(
        "/usr/bin/python3",
        "-I",
        "-c",
        r"""
import socket
with socket.socket(socket.AF_UNIX) as s:
    s.settimeout(5)
    s.connect("/run/skifflet-v0240-writer/api.sock")
    s.sendall(b"POST /v1.56/containers/inventory-cache-1/restart HTTP/1.1\r\nHost: local\r\nContent-Length: 0\r\n\r\n")
""",
        uid=WRITER,
    )


def verify_loss(previous, sibling):
    lose_reply()
    deadline = time.monotonic() + 40
    while time.monotonic() < deadline:
        state = compose()
        members = {row["service"]: row for row in state["items"]}
        if (
            state["phase"] == "running"
            and members["cache"]["invocation"] != previous[1]
        ):
            assert live(members["queue"]) == sibling
            [change] = state["changes"]
            assert change["action"] == "restart" and change["phase"] == "done"
            assert change["previous_invocation"] == previous[1]
            current = live(members["cache"])
            time.sleep(0.5)
            assert current == live(inventory()["cache"])
            print("Interrupted HTTP reply reconciled to one completed native restart.")
            return
        time.sleep(0.2)
    raise TimeoutError("restart did not settle")


def trial():
    assert hashlib.sha256(Path("docker").read_bytes()).hexdigest() == CLI_SHA256
    version = json.loads(observe("version", "--format", "{{json .}}"))
    assert version["Client"]["Version"] == "29.9.3"
    assert version["Server"]["Version"] == "0.24.0-dev.1"
    assert version["Server"]["ApiVersion"] == "1.56"
    assert compose()["phase"] == "down" and not observe("volume", "ls", "-q")
    file = "inventory.yaml"
    try:
        compose("up")
        rows = inventory()
        sibling = live(rows["queue"])
        first = live(rows["cache"])
        cid = first[0]
        created = inspect(CACHE)["Created"]
        vid = volume()

        def verify(running):
            rows = inventory()
            assert live(rows["queue"]) == sibling
            assert identity(rows["cache"]) == cid
            detail = inspect(CACHE)
            assert detail["Id"] == cid and detail["Created"] == created
            assert detail["State"]["Running"] == running
            assert volume() == vid
            assert rows["cache"]["storage"]["volumes"][0]["id"] == vid
            assert set(observe("ps", "-q", "--no-trunc").splitlines()) == (
                {sibling[0], cid} if running else {sibling[0]}
            )
            if running:
                deadline = time.monotonic() + 15
                while "Health" not in detail["State"] and time.monotonic() < deadline:
                    time.sleep(0.2)
                    detail = inspect(cid)
                assert detail["State"]["Health"]["Status"] == "healthy"
                return live(rows["cache"])
            assert rows["cache"]["exit"] == detail["State"]["ExitCode"] == 0
            assert cid in observe("ps", "-aq", "--no-trunc")
            return rows["cache"]["invocation"]

        permissions()
        assert control("start", CACHE) == CACHE and verify(True) == first
        assert control("stop", cid[:12]) == cid[:12]
        assert verify(False) == first[1]
        assert control("stop", CACHE) == CACHE and verify(False) == first[1]
        assert "unsupported" in control("rm", "-v", CACHE, reject=True)
        assert control("start", cid) == cid
        resumed = verify(True)
        assert resumed[1] != first[1] and resumed[3] != first[3]
        assert control("restart", CACHE) == CACHE
        restarted = verify(True)
        assert restarted[1] != resumed[1] and restarted[3] != resumed[3]
        print(
            "Start, stop, restart, repeated requests, IDs, creation time, sibling process and volume verified."
        )
        verify_loss(restarted, sibling)
        assert verify(True)[1] != restarted[1]
        control("stop", CACHE)
        control("restart", cid)
        verify(True)
        control("stop", CACHE)
        verify(False)
        assert control("rm", cid) == cid
        assert set(inventory()) == {"queue"} and live(inventory()["queue"]) == sibling
        assert observe("ps", "-aq", "--no-trunc") == sibling[0]
        assert "no such" in control("start", cid, reject=True)
        assert volume() == vid
        control("stop", QUEUE)
        control("start", QUEUE)
        assert live(inventory()["queue"])[0] == sibling[0]
        control("stop", QUEUE)
        control("rm", QUEUE)
        assert compose()["phase"] == "down" and not observe("ps", "-aq")
        assert volume() == vid
        print(
            "Removed only stopped members. Last removal closed the generation and retained its volume."
        )
        compose("up")
        replacement = live(inventory()["cache"])
        assert replacement[0] != cid and volume() == vid
        assert "no such" in control("stop", cid, reject=True)
        assert live(inventory()["cache"]) == replacement
        compose("down")
        file = "next.yaml"
        compose("up", file)
        before = live(inventory(file)["cache"])
        assert "outside lifecycle grant" in control("stop", CACHE, reject=True)
        assert live(inventory(file)["cache"]) == before
        compose("down", file)
        assert volume() == vid
        assert json.loads(
            run("./skifflet", "volume", "rm", VOLUME, "--id", vid, "--json")
        )["removed"]
        assert not observe("volume", "ls", "-q")
        print(
            "Stale ID and ungranted revision rejected. Removed only the verified synthetic volume."
        )
    finally:
        if compose(file=file)["phase"] != "down":
            compose("down", file)


if __name__ == "__main__":
    if not __debug__ or os.getuid() != 0 or len(sys.argv) != 1:
        raise SystemExit("Run as operator with assertions in the disposable guest")
    os.chdir(ROOT)
    run("systemd-detect-virt", "--vm")
    trial()
