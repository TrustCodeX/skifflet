"""Original Docker CLI trial in a dedicated, isolated guest."""

import hashlib
import http.client
import json
import os
import re
import signal
import socket
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path("/opt/skifflet-v0310")
RUNTIME = "/run/skifflet-v0310"
HOME = RUNTIME + "-user"
DIGEST = "sha256:47e8a8e752c64dd4f9135800f970f5a666ad53e2d3fea8e2fba8eea4ebe6fb1a"
IMAGE = "busybox@" + DIGEST
ALPINE = "alpine:3.22"
ALPINE_DIGEST = "sha256:9db2934886712d877c932e07249c75a59e6ca27adfbccc05261987a17bef2d63"
CONTEXT = "skifflet-jobs"


def docker(*args, code=0, refuse=False, stderr="", exact=False):
    r = subprocess.run(
        [
            "setpriv",
            "--reuid=65524",
            "--regid=65524",
            "--clear-groups",
            "--no-new-privs",
            "./docker",
            "--context",
            CONTEXT,
            *args,
        ],
        env={
            "HOME": HOME,
            "PATH": "/usr/bin:/bin",
            "DOCKER_CONFIG": HOME + "/config",
            "LC_ALL": "C",
        },
        text=True,
        capture_output=True,
        timeout=105,
        check=False,
    )
    if refuse:
        assert (
            r.returncode != 0
            and not r.stdout
            and "Error response from daemon" in r.stderr
        ), (args, r.returncode, r.stderr[:180])
    else:
        assert r.returncode == code and r.stderr == stderr, (
            args,
            r.returncode,
            r.stderr[:180],
        )
    return r.stdout if exact else r.stdout.strip()


def native(op):
    v = json.loads(subprocess.check_output(["./skifflet", op, "--json"], timeout=8))
    assert v["outcome"] == "ok"
    return v["items"]


DATA = "boot-data"
STATE = Path("/var/lib/skifflet-v0310")
PROOF = STATE / "before.json"
BODY = "skifflet-v0310"
PORT = "127.0.0.1:18080:8080/tcp"
SERVICE = ["-d", "--init", "--restart=unless-stopped"]


def inspect(key):
    [v] = json.loads(docker("inspect", key))
    return v


def volume(*args, outcome="ok"):
    result = subprocess.run(
        ["./skifflet", "volume", *args, "--json"],
        capture_output=True, text=True, timeout=8, check=False,
    )
    record = json.loads(result.stdout)
    assert record["outcome"] == outcome, record
    return record


def preflight():
    assert __debug__ and os.getuid() == 0
    os.chdir(ROOT)
    subprocess.run(["systemd-detect-virt", "--quiet", "--vm"], check=True)
    assert not Path("/run/docker.sock").exists()
    assert Path(RUNTIME + "/execution-enabled").is_file()
    assert hashlib.sha256(Path("docker").read_bytes()).hexdigest() == (
        "be24a4c6ba82b1db4f53bc34adc778bbeae12ab3b5bdaeab7d15846c0e5976bc"
    )
    assert docker("version", "--format", "{{.Client.Version}} {{.Server.Version}}") == (
        "29.9.3 0.31.0-dev.1"
    )
    assert {i["digest"] for i in native("images")} == {DIGEST, ALPINE_DIGEST}
    assert subprocess.check_output(
        ["systemctl", "is-active", "skifflet-v0310-guard.timer"], text=True
    ).strip() == "active"


def history(key):
    with sqlite3.connect(f"file:{STATE}/ledger.db?mode=ro", uri=True) as db:
        return db.execute(
            """SELECT h.generation,a.id,json_extract(intent,'$.boot'),
              json_extract(progress,'$.clean'),json_extract(progress,'$.result.code')
              FROM standalone_history h JOIN attempts a ON a.id=h.invocation
              WHERE h.container=? ORDER BY h.generation""", [key],
        ).fetchall()


def boot():
    return Path("/proc/sys/kernel/random/boot_id").read_text().strip()


def until(key, state):
    for _ in range(60):
        v = inspect(key)
        if v["State"]["Status"] == state:
            return v
        time.sleep(0.1)
    raise AssertionError((state, v["State"]))


def retries():
    assert not docker("ps", "-aq")
    assert docker(
        "run", "--name", "foreground", "--init", ALPINE, "sh", "-c",
        'printf "pid=%s\\n" "$$"; id -u', exact=True,
    ) == "pid=2\n65532\n"
    docker("rm", "foreground")
    for rule in ["always", "on-failure", "on-failure:3"]:
        docker("create", "--restart=" + rule, ALPINE, "true", refuse=True)
    assert not docker("ps", "-aq")
    for name, command, code, count in [
        ("failed", "exit 42", 42, 2),
        ("success", "exit 0", 0, 0),
    ]:
        key = docker(
            "run", "-d", "--name", name, "--init", "--restart=on-failure:2",
            ALPINE, "sh", "-c", command,
        )
        assert docker("wait", key) == str(code)
        record = inspect(key)
        assert record["RestartCount"] == count and record["Id"] == key
        assert record["HostConfig"]["RestartPolicy"] == {
            "Name": "on-failure", "MaximumRetryCount": 2,
        }
        attempts = history(key)
        assert [a[0] for a in attempts] == list(range(count + 1))
        assert len({a[1] for a in attempts}) == len(attempts)
        assert all(a[2:] == (boot(), 1, code) for a in attempts)
        docker("rm", key)
    key = docker("run", *SERVICE, "--name", "cancel", ALPINE, "true")
    assert until(key, "restarting")["State"]["Restarting"]
    docker("stop", key)
    time.sleep(2)
    assert len(history(key)) == 1 and inspect(key)["State"]["Status"] == "exited"
    docker("rm", key)
    print("PID 2, exact streams, retry budget, successful exit and cancellation verified")


def response():
    for _ in range(35):
        conn = http.client.HTTPConnection("127.0.0.1", 18080, timeout=1)
        try:
            conn.request("GET", "/index.html", headers={"Connection": "close"})
            r = conn.getresponse()
            assert r.status == 200 and r.read(4096) == BODY.encode()
            return
        except (OSError, http.client.HTTPException):
            time.sleep(0.1)
        finally:
            conn.close()
    raise AssertionError("HTTP unavailable")


def limits(key):
    invocation = history(key)[-1][1]
    cg = Path("/sys/fs/cgroup/skifflet.slice", f"skifflet-{invocation}.service", "workload")
    assert int((cg / "memory.max").read_text()) == 64 << 20
    assert int((cg / "pids.max").read_text()) == 32
    quota, period = map(int, (cg / "cpu.max").read_text().split())
    assert quota == period
    processes = {}
    for pid in (cg / "cgroup.procs").read_text().split():
        proc = Path("/proc", pid)
        try:
            lines = (proc / "status").read_text().splitlines()
        except FileNotFoundError:
            continue
        fields = dict(line.split(":", 1) for line in lines)
        for key in ("Uid", "Gid"):
            assert fields[key].split() == ["65532"] * 4
        processes[int(fields["NSpid"].split()[-1])] = proc
    assert (processes[1] / "comm").read_text().strip() == "skifflet-init"
    assert 2 in processes and (processes[2] / "comm").read_text().strip() != "skifflet-init"
    assert os.readlink(processes[1] / "ns/net") != os.readlink("/proc/self/ns/net")
    routes = (processes[1] / "net/route").read_text().splitlines()[1:]
    assert all(line.split()[1] != "00000000" for line in routes)
    mounts = [line.split() for line in (processes[1] / "mountinfo").read_text().splitlines()]
    assert any(m[4] == "/" and "ro" in m[5].split(",") for m in mounts)


def free():
    with socket.socket() as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", 18080))
        sock.listen()


def before():
    assert not PROOF.exists() and not volume("ls")["items"] and not docker("ps", "-aq")
    free()
    docker("run", "--name", "seed", "-v", DATA + ":/data", ALPINE, "sh", "-c",
           f"printf %s {BODY} > /data/index.html")
    docker("rm", "seed")
    vid = volume("inspect", DATA)["id"]
    web = docker(
        "run", *SERVICE, "--name", "web", "-v", DATA + ":/data:ro", "-p", PORT,
        IMAGE, "httpd", "-f", "-p", "8080", "-h", "/data",
    )
    response()
    limits(web)
    peer = docker(
        "run", *SERVICE, "--name", "paused", ALPINE, "sh", "-c",
        'trap "exit 23" TERM; while :; do sleep 0.1; done',
    )
    time.sleep(0.5)
    limits(peer)
    docker("stop", peer)
    assert docker("wait", peer) == "23"
    assert inspect(peer)["RestartCount"] == 0
    response()
    with PROOF.open("x") as f:
        json.dump(dict(web=web, peer=peer, volume=vid, boot=boot(),
                       invocation=history(web)[0][1]), f)
        f.flush()
        os.fsync(f.fileno())
    print("HTTP online. Manual stop forwarded TERM, reaped the child and preserved exit 23.")


UNIT = "skifflet-v0310.service"


def property_of(unit, key):
    return subprocess.check_output(
        ["systemctl", "show", unit, "-p", key, "--value"], text=True
    ).strip()


def confirm_replacement(key, count):
    for _ in range(200):
        rows = history(key)
        if len(rows) == count + 1:
            break
        time.sleep(0.1)
    assert len(rows) == count + 1, rows
    assert len({row[1] for row in rows}) == len(rows)
    for generation, invocation, current_boot, clean, _ in rows[:-1]:
        assert clean and current_boot == boot() and generation < count
        assert not Path("/sys/fs/cgroup/skifflet.slice", f"skifflet-{invocation}.service").exists()
    info = until(key, "running")
    assert info["Id"] == key and info["RestartCount"] == count
    assert docker("ps", "-q", "--no-trunc") == key
    assert len(native("ps")) == 1
    limits(key)
    response()


def faults():
    proof = json.loads(PROOF.read_text())
    key = proof["web"]
    assert proof["boot"] == boot() and len(history(key)) == 1
    assert inspect(proof["peer"])["State"]["Status"] == "exited"
    assert not Path(RUNTIME + "/drain").exists()
    limits(key)
    response()
    controller = property_of(UNIT, "InvocationID")
    assert controller and property_of(UNIT, "NRestarts") == "0"
    assert Path("/proc", property_of(UNIT, "MainPID"), "exe").resolve() == ROOT / "skifflet-engine"
    subprocess.run(["systemctl", "kill", "--kill-whom=main", "--signal=KILL", UNIT], check=True)
    confirm_replacement(key, 1)
    assert property_of(UNIT, "InvocationID") != controller
    assert property_of(UNIT, "NRestarts") == "1"
    with sqlite3.connect(f"file:{STATE}/ledger.db?mode=ro", uri=True) as db:
        assert db.execute(
            "SELECT json_extract(progress,'$.route_lost') FROM attempts WHERE id=?",
            [proof["invocation"]],
        ).fetchone() == (1,)
    print("Controller replaced once. Old route retired and HTTP restored.")

    # Kill only PID 2 of the verified replacement. A pidfd prevents PID reuse.
    invocation = history(key)[1][1]
    assert re.fullmatch("[0-9a-f]{32}", invocation)
    group = f"/skifflet.slice/skifflet-{invocation}.service/workload"
    tasks = Path("/sys/fs/cgroup" + group, "cgroup.procs")
    for pid in tasks.read_text().split():
        proc = Path("/proc", pid)
        fd = os.pidfd_open(int(pid))
        try:
            if not re.search(r"^NSpid:.*\s2$", (proc / "status").read_text(), re.M):
                continue
            assert (proc / "cgroup").read_text().strip() == "0::" + group
            assert (proc / "comm").read_text().strip() == "httpd"
            signal.pidfd_send_signal(fd, signal.SIGKILL)
            break
        finally:
            os.close(fd)
    else:
        raise AssertionError("No verified application child")
    confirm_replacement(key, 2)
    assert history(key)[1][-1] == 137
    assert property_of(UNIT, "NRestarts") == "1"
    assert volume("inspect", DATA)["id"] == proof["volume"]
    assert len(history(proof["peer"])) == 1
    assert not Path(RUNTIME + "/drain").exists()
    print("Application exit 137. New invocation, same controller and HTTP bytes.")


def after():
    proof = json.loads(PROOF.read_text())
    assert boot() != proof["boot"]
    web, peer = proof["web"], proof["peer"]
    info = until(web, "running")
    assert info["Id"] == web and info["RestartCount"] == 3
    assert info["HostConfig"]["Init"] and info["HostConfig"]["RestartPolicy"]["Name"] == "unless-stopped"
    assert docker("ps", "-q", "--no-trunc") == web
    assert inspect(peer)["State"]["Status"] == "exited"
    assert inspect(peer)["State"]["ExitCode"] == 23 and len(history(peer)) == 1
    old, second, third, new = history(web)
    assert len({old[1], second[1], third[1], new[1]}) == 4
    assert all(row[2] == proof["boot"] and row[3] for row in [old, second, third])
    assert third[4] in (0, 143)
    assert property_of(UNIT, "NRestarts") == "0"
    assert old[1] == proof["invocation"] and old[2] == proof["boot"]
    assert new[1] != old[1] and new[2] == boot()
    assert volume("inspect", DATA)["id"] == proof["volume"]
    limits(web)
    response()
    print("New boot, one replacement invocation, stable HTTP container and volume, manual stop preserved")
    docker("stop", web)
    assert docker("wait", web) in ("0", "143")
    time.sleep(2)
    assert len(history(web)) == 4 and not docker("ps", "-q")
    docker("rm", web)
    docker("rm", peer)
    assert volume("inspect", DATA)["id"] == proof["volume"]
    docker("run", "--name", "retire", "-v", DATA + ":/data", ALPINE, "sh", "-c",
           f'test "$(cat /data/index.html)" = "{BODY}" && unlink /data/index.html')
    docker("rm", "retire")
    assert volume("rm", DATA, "--id", proof["volume"])["removed"]
    assert not docker("ps", "-aq") and not volume("ls")["items"] and not native("ps")
    free()
    Path(RUNTIME + "/execution-enabled").unlink()
    docker("create", ALPINE, "true", refuse=True)
    assert not docker("ps", "-aq")
    print("Manual stop and exact empty volume cleanup verified")


if __name__ == "__main__":
    phases = {"retries": retries, "before": before, "faults": faults, "after": after}
    if not __debug__ or os.getuid() or len(sys.argv) != 2 or sys.argv[1] not in phases:
        raise SystemExit("Run as operator with retries, before, faults or after")
    preflight()
    phases[sys.argv[1]]()
