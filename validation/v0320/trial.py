"""Original Docker CLI trial in a dedicated, isolated guest."""

import hashlib
import http.client
import json
import os
import socket
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path("/opt/skifflet-v0320")
RUNTIME = "/run/skifflet-v0320"
POLICY = Path("/etc/skifflet-v0320/execution.json")
DEMO = POLICY.with_name("demo.json")
TRIAL = ROOT / "trial.json"
DIGEST = "sha256:47e8a8e752c64dd4f9135800f970f5a666ad53e2d3fea8e2fba8eea4ebe6fb1a"
IMAGE = "busybox@" + DIGEST
ALPINE = "alpine:3.22"
ALPINE_DIGEST = "sha256:9db2934886712d877c932e07249c75a59e6ca27adfbccc05261987a17bef2d63"
CONTEXT = "skifflet"


def docker(*args, code=0, refuse=False, stderr="", exact=False):
    r = subprocess.run(
        ["./client", *args],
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
STATE = Path("/var/lib/skifflet-v0320")
PROOF = STATE / "before.json"
BODY = "skifflet-v0320"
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
    assert not Path(RUNTIME + "/execution-enabled").exists()
    assert docker("context", "show") == CONTEXT
    assert docker("context", "inspect", CONTEXT, "--format", "{{.Endpoints.docker.Host}}") == (
        "unix:///run/skifflet-v0320-standalone/api.sock"
    )
    for unit in ["skifflet-v0320", "skifflet-v0320-docker"]:
        subprocess.run(["systemctl", "is-enabled", "--quiet", unit], check=True)
        subprocess.run(["systemctl", "is-active", "--quiet", unit], check=True)
    assert hashlib.sha256(Path("docker").read_bytes()).hexdigest() == (
        "be24a4c6ba82b1db4f53bc34adc778bbeae12ab3b5bdaeab7d15846c0e5976bc"
    )
    assert docker("version", "--format", "{{.Client.Version}} {{.Server.Version}}") == (
        "29.9.3 0.32.0-dev.1"
    )
    assert {i["digest"] for i in native("images")} == {DIGEST, ALPINE_DIGEST}
    assert subprocess.check_output(
        ["systemctl", "is-active", "skifflet-v0320-guard.timer"], text=True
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


UNIT = "skifflet-v0320.service"


def property_of(unit, key):
    return subprocess.check_output(
        ["systemctl", "show", unit, "-p", key, "--value"], text=True
    ).strip()


def after():
    proof = json.loads(PROOF.read_text())
    assert boot() != proof["boot"]
    web, peer = proof["web"], proof["peer"]
    info = until(web, "running")
    assert info["Id"] == web and info["RestartCount"] == 1
    assert info["HostConfig"]["Init"] and info["HostConfig"]["RestartPolicy"]["Name"] == "unless-stopped"
    assert docker("ps", "-q", "--no-trunc") == web
    assert inspect(peer)["State"]["Status"] == "exited"
    assert inspect(peer)["State"]["ExitCode"] == 23 and len(history(peer)) == 1
    old, new = history(web)
    assert old[3] and old[4] in (0, 143)
    assert POLICY.read_bytes() == TRIAL.read_bytes()
    assert property_of(UNIT, "NRestarts") == "0"
    assert old[1] == proof["invocation"] and old[2] == proof["boot"]
    assert new[1] != old[1] and new[2] == boot()
    assert volume("inspect", DATA)["id"] == proof["volume"]
    limits(web)
    response()
    print("New boot, one replacement invocation, stable HTTP container and volume, manual stop preserved")
    POLICY.unlink()
    docker("create", ALPINE, "id", refuse=True)
    assert inspect(web)["State"]["Status"] == "running"
    response()
    docker("stop", web)
    assert docker("wait", web) in ("0", "143")
    time.sleep(2)
    assert len(history(web)) == 2 and not docker("ps", "-q")
    docker("rm", web)
    docker("rm", peer)
    assert volume("inspect", DATA)["id"] == proof["volume"]
    publish(TRIAL.read_bytes())
    docker("run", "--name", "retire", "-v", DATA + ":/data", ALPINE, "sh", "-c",
           f'test "$(cat /data/index.html)" = "{BODY}" && unlink /data/index.html')
    docker("rm", "retire")
    assert volume("rm", DATA, "--id", proof["volume"])["removed"]
    assert not docker("ps", "-aq") and not volume("ls")["items"] and not native("ps")
    free()
    publish(DEMO.read_bytes())
    demo()


def publish(content, mode=0o400):
    assert property_of("skifflet-v0320-guard.timer", "ActiveState") == "active"
    tmp = POLICY.with_suffix(".new")
    with tmp.open("xb") as f:
        os.fchmod(f.fileno(), mode)
        f.write(content)
        f.flush()
        os.fsync(f.fileno())
    tmp.replace(POLICY)
    fd = os.open(POLICY.parent, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def demo():
    assert POLICY.read_bytes() == DEMO.read_bytes()
    result = docker("run", "--name", "demo", ALPINE, "id")
    assert result.startswith("uid=65532") and "gid=65532" in result
    docker("rm", "demo")
    docker("create", ALPINE, "id", "-u", refuse=True)
    docker("create", ALPINE, "sh", refuse=True)
    docker("create", "-v", DATA + ":/data", ALPINE, "id", refuse=True)
    docker("create", "--init", ALPINE, "id", refuse=True)
    docker("create", IMAGE, "id", refuse=True)
    assert not docker("ps", "-aq") and not volume("ls")["items"]
    print("Only the offline demo remains authorized:", result)


def admission():
    assert not PROOF.exists() and not POLICY.exists()
    assert not docker("ps", "-aq") and not volume("ls")["items"]
    content = DEMO.read_bytes()
    docker("create", ALPINE, "id", refuse=True)
    POLICY.symlink_to(DEMO)
    docker("create", ALPINE, "id", refuse=True)
    POLICY.unlink()
    for data, mode in [
        (b"{}", 0o400), (b"{", 0o400),
        (content, 0o644), (content + b" " * 16384, 0o400),
        (content.replace(ALPINE_DIGEST.encode(), b"sha256:" + b"0" * 64), 0o400),
    ]:
        publish(data, mode)
        docker("create", ALPINE, "id", refuse=True)
    assert not docker("ps", "-aq")
    publish(content)
    demo()
    key = docker("create", "--name", "revoked", ALPINE, "id")
    POLICY.unlink()
    docker("start", key, refuse=True)
    assert not history(key)
    publish(b"{")
    assert inspect(key)["State"]["Status"] == "created"
    docker("rm", key)
    assert not docker("ps", "-aq")
    publish(TRIAL.read_bytes())
    for opts in [
        ["--init", "--restart=unless-stopped", "-v", DATA + ":/data", "-p", PORT],
        ["--init", "--restart=unless-stopped", "-v", DATA + ":/data:ro"],
    ]:
        docker("run", "-d", *opts, IMAGE, "httpd", "-f", "-p", "8080", "-h", "/data", refuse=True)
    assert not docker("ps", "-aq") and not volume("ls")["items"]
    print("Invalid grants, changed targets and post-create revocation refused")


if __name__ == "__main__":
    phases = {"admission": admission, "before": before, "after": after}
    if not __debug__ or os.getuid() or len(sys.argv) != 2 or sys.argv[1] not in phases:
        raise SystemExit("Run as operator with admission, before or after")
    preflight()
    phases[sys.argv[1]]()
