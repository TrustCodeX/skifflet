"""Original Docker CLI trial in a dedicated, isolated guest."""

import hashlib
import http.client
import json
import os
import re
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path("/opt/skifflet-v0280")
RUNTIME = "/run/skifflet-v0280"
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


DATA = "demo-data"
MOUNT = DATA + ":/data"
LOOPBACK = ("127.0.0.1", 18080)
PORT = "127.0.0.1:18080:8080/tcp"
VALUE = "skifflet=0.28-verified"
SERVER = 'printf "%s" "$MESSAGE" > /data/index.html || exit 2; timeout 7 httpd -f -p 8080 -h /data; test "$?" -eq 143'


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


def free():
    with socket.socket() as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(LOOPBACK)
        sock.listen()


def collision():
    key = docker("create", "--name", "blocked", "-p", PORT, ALPINE, "sleep", "2")
    with socket.socket() as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(LOOPBACK)
        sock.listen()
        docker("start", key, refuse=True)
        info = inspect(key)
        assert info["State"]["Status"] == "created"
        assert not info["NetworkSettings"]["Ports"] and not native("ps")
    docker("start", key)
    assert docker("wait", key) == "0"
    docker("rm", key)
    free()
    print("Collision left the object created. Retry and release passed.")


def get():
    for _ in range(30):
        c = http.client.HTTPConnection(*LOOPBACK, timeout=1)
        try:
            c.request("GET", "/index.html", headers={"Connection": "close"})
            response = c.getresponse()
            assert response.status == 200, response.status
            assert response.read(4096) == VALUE.encode()
            return
        except (OSError, http.client.HTTPException):
            time.sleep(0.05)
        finally:
            c.close()
    raise AssertionError("No HTTP response")


def web():
    key = docker(
        "run", "-d", "--name", "web", "-v", MOUNT,
        "-e", "MESSAGE=" + VALUE, "-p", PORT, IMAGE, "sh", "-c", SERVER,
    )
    get()
    print("HTTP 200 with the expected body")
    return key


def limits():
    [row] = native("ps")
    assert row["phase"] == "running"
    cg = Path(
        "/sys/fs/cgroup/skifflet.slice",
        f"skifflet-{row['invocation']}.service",
        "workload",
    )
    assert int((cg / "memory.max").read_text()) == 64 << 20
    assert int((cg / "pids.max").read_text()) == 32
    quota, period = map(int, (cg / "cpu.max").read_text().split())
    assert quota == period
    pid = (cg / "cgroup.procs").read_text().split()[0]
    proc = Path("/proc", pid)
    status = (proc / "status").read_text()
    for field in ("Uid", "Gid"):
        assert re.search(rf"^{field}:\s+65532\s+65532\s+65532\s+65532$", status, re.M)
    assert os.readlink(proc / "ns/net") != os.readlink("/proc/self/ns/net")
    routes = (proc / "net/route").read_text().splitlines()[1:]
    assert routes and all(line.split()[1] != "00000000" for line in routes)
    mounts = [line.split() for line in (proc / "mountinfo").read_text().splitlines()]
    assert any(m[4] == "/" and "ro" in m[5].split(",") for m in mounts)
    assert any(m[4] == "/data" and {"rw", "noexec", "nosuid", "nodev"} <= set(m[5].split(",")) for m in mounts)


def refusals():
    before = volume("ls")
    for flags in [
        ["-v", "other:/data"],
        ["-v", "/tmp:/data"],
        ["-v", "/data"],
        ["-v", DATA + ":/etc"],
        ["-v", MOUNT, "-v", "other:/extra"],
        ["-v", MOUNT, "-e", "UNKNOWN=demo"],
        ["-e", "PATH=/tmp"],
        ["-e", "MESSAGE=" + "x" * 257],
        ["-p", "18080:8080"],
        ["-p", "127.0.0.1:18080:8080/udp"],
        ["-p", "127.0.0.1:18080:9090"],
        ["-p", "127.0.0.1:18081:8080"],
        ["--network", "host"],
        ["--privileged"],
        ["--user", "0"],
    ]:
        docker("create", *flags, ALPINE, "true", refuse=True)
    assert not docker("ps", "-aq") and native("ps") == []
    assert volume("ls") == before
    free()
    print("15 invalid creates refused with unchanged inventory")
    # The CLI resolves repeated -e flags before sending the request.
    key = docker("create", "-e", "MESSAGE=a", "-e", "MESSAGE=b", ALPINE, "true")
    assert inspect(key)["Config"]["Env"] == ["MESSAGE=b"]
    docker("rm", key)


def serve():
    key = web()
    limits()
    v = inspect(key)
    assert v["Config"]["Env"] == ["MESSAGE=" + VALUE]
    assert v["State"]["Running"]
    assert v["Mounts"][0]["Name"] == DATA and v["Mounts"][0]["RW"]
    assert v["Mounts"][0]["Destination"] == "/data"
    assert v["NetworkSettings"]["Ports"] == v["HostConfig"]["PortBindings"]
    assert docker("ps", "--format", "{{.Ports}}") == "127.0.0.1:18080->8080/tcp"
    vid = volume("inspect", DATA)["id"]
    docker("create", "-v", MOUNT, IMAGE, "true", refuse=True)
    assert docker("wait", key) == "0"
    assert not inspect(key)["NetworkSettings"]["Ports"]
    assert not docker("ps", "-a", "--format", "{{.Ports}}")
    free()
    docker("rm", key)
    assert volume("inspect", DATA)["id"] == vid
    print("Limits, namespace, route, mount flags, exclusive ownership and withdrawal passed")
    return vid


def persistence(vid):
    assert volume("inspect", DATA)["id"] == vid
    assert docker(
        "run", "--name", "reader", "-v", MOUNT + ":ro",
        ALPINE, "cat", "/data/index.html", exact=True,
    ) == VALUE
    assert not inspect("reader")["Mounts"][0]["RW"]
    docker("rm", "reader")
    docker(
        "run", "--name", "readonly", "-v", MOUNT + ":ro",
        ALPINE, "sh", "-c", "echo denied > /data/forbidden", code=1,
        stderr="/bin/sh: can't create /data/forbidden: Read-only file system\n",
    )
    docker("rm", "readonly")
    volume("rm", DATA, "--id", "0" * 32, outcome="conflict")
    volume("rm", DATA, "--id", vid, outcome="conflict")
    print("Replacement read exact bytes. Write, stale ID and nonempty removal refused.")


def cleanup(vid):
    assert re.fullmatch("[a-f0-9]{32}", vid)
    assert volume("inspect", DATA)["id"] == vid
    assert not native("ps") and not docker("ps", "-aq")
    assert docker(
        "run", "--name", "retire", "-v", MOUNT,
        ALPINE, "sh", "-c",
        'test "$(cat /data/index.html)" = "' + VALUE + '" && unlink /data/index.html',
    ) == ""
    # Even an exited object retains its reservation until removal.
    volume("rm", DATA, "--id", vid, outcome="conflict")
    docker("rm", "retire")
    assert volume("rm", DATA, "--id", vid)["removed"]
    assert not volume("ls")["items"] and not native("ps") and not docker("ps", "-aq")
    free()
    print("Reference guard, exact empty volume removal and final release passed.")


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
        "29.9.3 0.28.0-dev.1"
    )
    assert {i["digest"] for i in native("images")} == {DIGEST, ALPINE_DIGEST}
    assert not docker("ps", "-aq") and not native("ps")
    free()


def trial():
    refusals()
    collision()
    vid = serve()
    persistence(vid)
    cleanup(vid)


if __name__ == "__main__":
    if not __debug__ or os.getuid() or sys.argv[1:]:
        raise SystemExit("Run as the operator in a fresh lab deployment")
    preflight()
    assert not volume("ls")["items"]
    trial()
