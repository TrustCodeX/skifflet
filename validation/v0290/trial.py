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
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path("/opt/skifflet-v0290")
RUNTIME = "/run/skifflet-v0290"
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
ASSETS = "demo-assets"
MOUNTS = ["-v", DATA + ":/data", "-v", ASSETS + ":/assets:ro"]
PORTS = ["-p", "127.0.0.1:18080:8081/tcp", "-p", "127.0.0.1:18081:8080/tcp"]
ENV = ["-e", "MESSAGE=live", "-e", "LABEL=skifflet"]
SERVER = (
    'printf "%s" "$LABEL=$MESSAGE" > /data/index.html || exit 2; '
    'httpd -f -p 8080 -h /data | httpd -f -p 8081 -h /assets'
)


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
        "29.9.3 0.29.0-dev.1"
    )
    assert {i["digest"] for i in native("images")} == {DIGEST, ALPINE_DIGEST}
    assert not docker("ps", "-aq") and not native("ps")
    free()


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
    assert any(m[4] == "/assets" and {"ro", "noexec", "nosuid", "nodev"} <= set(m[5].split(",")) for m in mounts)
    unit = cg.parent.name
    assert subprocess.check_output(
        ["systemctl", "show", "-p", "RuntimeMaxUSec", "--value", unit], text=True
    ).strip() == "infinity"


def free(ports=(18080, 18081)):
    for port in ports:
        with socket.socket() as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("127.0.0.1", port))
            sock.listen()


def responses():
    for port, expected in [(18080, b"assets-v1"), (18081, b"skifflet=live")]:
        for _ in range(20):
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=1)
            try:
                c.request("GET", "/index.html", headers={"Connection": "close"})
                response = c.getresponse()
                assert response.status == 200 and response.read(4096) == expected
                break
            except (OSError, http.client.HTTPException):
                time.sleep(0.1)
            finally:
                c.close()
        else:
            raise AssertionError(f"No response on {port}")


def seed():
    assert not volume("ls")["items"]
    docker(
        "run", "--name", "seed", "-v", ASSETS + ":/assets", "-e", "ASSET=assets-v1",
        ALPINE, "sh", "-c", 'printf "%s" "$ASSET" > /assets/index.html',
    )
    docker("rm", "seed")


def serve():
    key = docker("run", "-d", "--name", "web", *MOUNTS, *PORTS, *ENV, IMAGE, "sh", "-c", SERVER)
    try:
        responses()
        limits()
        info = inspect(key)
        assert info["State"]["Running"]
        assert set(info["Config"]["Env"]) == {"MESSAGE=live", "LABEL=skifflet"}
        assert {(m["Name"], m["Destination"], m["RW"]) for m in info["Mounts"]} == {
            (DATA, "/data", True), (ASSETS, "/assets", False),
        }
        expected = {
            "8080/tcp": [{"HostIp": "127.0.0.1", "HostPort": "18081"}],
            "8081/tcp": [{"HostIp": "127.0.0.1", "HostPort": "18080"}],
        }
        assert info["HostConfig"]["PortBindings"] == info["NetworkSettings"]["Ports"] == expected
        listed = docker("ps", "--format", "{{.Ports}}")
        assert all(p in listed for p in ["127.0.0.1:18080->8081/tcp", "127.0.0.1:18081->8080/tcp"]), listed
        docker("create", "-v", DATA + ":/data", IMAGE, "true", refuse=True)
        docker("create", "-v", ASSETS + ":/assets", IMAGE, "true", refuse=True)
        print("Both HTTP responses, ports, mount flags, limits and exclusive claims verified")
        worker = docker(
            "run", "-d", "--name", "worker", ALPINE, "sh", "-c",
            'trap "exit 0" TERM; while :; do sleep 0.1; done',
        )
        with ThreadPoolExecutor(max_workers=1) as clients:
            waiting = clients.submit(docker, "wait", worker)
            try:
                time.sleep(16)
                responses()
                assert not waiting.done() and inspect(key)["State"]["Running"]
                print("Both services live and both endpoints responding after 16 seconds")
                time.sleep(64)
                responses()
                assert not waiting.done() and inspect(worker)["State"]["Running"]
            finally:
                docker("stop", worker)
            assert waiting.result(timeout=5) == "0"
        docker("rm", worker)
        responses()
        print("80-second wait, graceful worker stop and independent HTTP service verified")
    finally:
        if inspect(key)["State"]["Running"]:
            docker("stop", key)
    status = docker("wait", key)
    assert status in {"0", "137", "143"}, status
    print("Stop confirmed with exit status", status)
    assert not inspect(key)["NetworkSettings"]["Ports"]
    free()
    docker("rm", key)


def collision():
    key = docker("create", "--name", "blocked", *PORTS, ALPINE, "sleep", "2")
    with socket.socket() as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", 18081))
        sock.listen()
        docker("start", key, refuse=True)
        info = inspect(key)
        assert info["State"]["Status"] == "created"
        assert not info["NetworkSettings"]["Ports"] and not native("ps")
        free([18080])
    docker("start", key)
    assert docker("wait", key) == "0"
    docker("rm", key)
    free()
    print("Second bind failed, first rolled back. Retry of the same ID passed.")


def refusals():
    before = volume("ls")
    cases = [
        ["-v", "other:/data"],
        ["-v", "/tmp:/data"],
        ["-v", DATA + ":/assets"],
        ["-v", DATA + ":/data", "-v", DATA + ":/assets"],
        ["-v", DATA + ":/data", "-v", "other:/assets"],
        [*MOUNTS, "-e", "UNKNOWN=demo"],
        ["-e", "PATH=/tmp"],
        ["-e", "MESSAGE=" + "x" * 257],
        ["-p", "18080:8080"],
        ["-p", "127.0.0.1:18080:8080/udp"],
        ["-p", "127.0.0.1:18080:9090"],
        ["-p", "127.0.0.1:18082:8080"],
        ["-p", "127.0.0.1:18081:8080", "-p", "127.0.0.1:18081:8081"],
        ["--network", "host"],
        ["--privileged"],
        ["--user", "0"],
    ]
    for flags in cases:
        docker("create", *flags, ALPINE, "true", refuse=True)
    assert not docker("ps", "-aq") and not native("ps")
    assert volume("ls") == before
    free()
    print(len(cases), "invalid creates refused with unchanged inventory")


def identities():
    items = volume("ls")["items"]
    ids = {v["name"]: v["id"] for v in items}
    assert set(ids) == {DATA, ASSETS} and len(set(ids.values())) == 2
    assert all(re.fullmatch("[a-f0-9]{32}", key) for key in ids.values())
    return ids


def persistence(ids):
    assert identities() == ids
    for name, target, expected in [
        (DATA, "/data", "skifflet=live"), (ASSETS, "/assets", "assets-v1"),
    ]:
        assert docker(
            "run", "--name", "reader", "-v", f"{name}:{target}:ro",
            ALPINE, "cat", target + "/index.html", exact=True,
        ) == expected
        docker("rm", "reader")
        volume("rm", name, "--id", ids[name], outcome="conflict")
    docker(
        "run", "--name", "readonly", *MOUNTS, ALPINE, "sh", "-c",
        "echo denied > /assets/forbidden", code=1,
        stderr="/bin/sh: can't create /assets/forbidden: Read-only file system\n",
    )
    docker("rm", "readonly")
    print("Both identities and bodies persisted. Read-only write and nonempty removal refused.")


def cleanup(ids):
    assert not native("ps") and not docker("ps", "-aq")
    assert identities() == ids
    for name, target, expected in [
        (DATA, "/data", "skifflet=live"), (ASSETS, "/assets", "assets-v1"),
    ]:
        path = target + "/index.html"
        assert docker(
            "run", "--name", "retire", "-v", f"{name}:{target}",
            ALPINE, "sh", "-c", f'test "$(cat {path})" = "{expected}" && unlink {path}',
        ) == ""
        volume("rm", name, "--id", ids[name], outcome="conflict")
        docker("rm", "retire")
        volume("rm", name, "--id", "0" * 32, outcome="conflict")
        assert volume("rm", name, "--id", ids[name])["removed"]
    assert not volume("ls")["items"] and not native("ps") and not docker("ps", "-aq")
    free()
    print("Both exact empty volume removals and final release passed.")


def foreground():
    docker("run", "--name", "short", ALPINE, "sleep", "20", code=137)
    assert inspect("short")["State"]["ExitCode"] == 137
    docker("rm", "short")
    print("The foreground job kept the batch deadline")


def trial():
    refusals()
    collision()
    foreground()
    serve()
    ids = identities()
    persistence(ids)
    cleanup(ids)


if __name__ == "__main__":
    if not __debug__ or os.getuid() or sys.argv[1:]:
        raise SystemExit("Run as the operator in a fresh lab deployment")
    preflight()
    seed()
    trial()
