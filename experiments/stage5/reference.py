"""Offline Docker reference profile. Only a private root-owned Unix socket."""
import http.client
import io
import json
import socket
import subprocess
import tarfile
from pathlib import Path

from common import (BIN, CG, ROOT, check, cmd, digest, live, original, service, wait)

SOCK = "/run/s5-docker.sock"
DAEMON = "s5-docker.service"
RUNTIME = "s5-runtime.service"


class Client(http.client.HTTPConnection):
    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(25)
        self.sock.connect(SOCK)


def api(path, body=None, method=None):
    conn = Client("localhost")
    try:
        conn.request(method or ("GET" if body is None else "POST"), "/v1.45" + path,
                     None if body is None else json.dumps(body), {"Content-Type": "application/json"})
        reply = conn.getresponse()
        raw = reply.read()
        check(200 <= reply.status < 300, (path, reply.status, raw[:400]))
        return json.loads(raw) if raw else None
    finally:
        conn.close()


def listing():
    return {c["Id"] for c in api("/containers/json?all=true") if c["State"] == "running"}


def available():
    try:
        return api("/info")
    except (OSError, http.client.HTTPException):
        return None


def start():
    service(RUNTIME, "-p", "KillMode=process", BIN / "containerd", "--config", "/dev/null")
    wait(lambda: Path("/run/containerd/containerd.sock").is_socket(), "containerd")
    service(DAEMON, BIN.parent / "sbin/dockerd", "--host=unix://" + SOCK, "--group=root",
            "--containerd=/run/containerd/containerd.sock", "--bridge=none", "--iptables=false",
            "--ip6tables=false", "--ip-forward=false", "--ip-masq=false", "--userland-proxy=false",
            "--log-driver=journald", "--live-restore", "--storage-driver=overlay2",
            "--exec-opt=native.cgroupdriver=systemd")
    info = wait(available, "Docker", 25)
    check(info["LiveRestoreEnabled"] and info["Driver"] == "overlay2" and info["CgroupDriver"] == "systemd"
          and info["LoggingDriver"] == "journald" and info["Containers"] == 0, "daemon settings")
    check(Path(SOCK).stat().st_gid == 0 and not Path(SOCK).stat().st_mode & 7, "public socket")
    return load_image()


def load_image():
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as archive:
        data = original.PAYLOAD.read_bytes()
        entry = tarfile.TarInfo("fixture")
        entry.mode, entry.size = 0o555, len(data)
        archive.addfile(entry, io.BytesIO(data))
        for name in ("tmp", "proc", "dev"):
            entry = tarfile.TarInfo(name)
            entry.type, entry.mode = tarfile.DIRTYPE, 0o555
            archive.addfile(entry)
    image = subprocess.check_output([BIN / "docker", "-H", "unix://" + SOCK, "import", "-", "s5:local"],
                                    input=buf.getvalue(), timeout=25).decode().strip()
    check(image.startswith("sha256:") and api("/images/s5:local/json")["Id"] == image, "image")
    return image


def config(image):
    seccomp = json.loads(original.TEMPLATE.read_text())["linux"]["seccomp"]
    # runc 1.1.15 opens its exec FIFO and enumerates /proc/self/fd after
    # installing seccomp. The static fixture seals these calls before readiness.
    for flags in (0o2000001, 0o2000000):
        seccomp["syscalls"].append(dict(names=["openat"], action="SCMP_ACT_ALLOW", args=[
            dict(index=2, value=flags, op="SCMP_CMP_EQ"),
            dict(index=3, value=0, op="SCMP_CMP_EQ"),
        ]))
    seccomp["syscalls"].append(dict(names=["getdents64", "fstatfs"], action="SCMP_ACT_ALLOW"))
    return dict(Image=image, Cmd=["/fixture", "term"], User="65532:65532", Hostname="fixture",
                Env=["PATH=/", "HOME=/tmp"], Tty=False, OpenStdin=False, WorkingDir="/",
                HostConfig=dict(NetworkMode="none", ReadonlyRootfs=True, CapDrop=["ALL"],
                                SecurityOpt=["no-new-privileges", "seccomp=" + json.dumps(seccomp)],
                                PidsLimit=32, Memory=67108864, MemorySwap=67108864,
                                CpuQuota=50000, CpuPeriod=100000, CgroupnsMode="private",
                                LogConfig=dict(Type="journald", Config={}),
                                Tmpfs={"/tmp": "rw,nodev,nosuid,noexec,size=8m,mode=1777"},
                                Ulimits=[dict(Name="nofile", Soft=256, Hard=256)]))


def launch(spec):
    key = api("/containers/create", spec)["Id"]
    api("/containers/" + key + "/start", {})
    return key


def inspect(key):
    obj = api("/containers/" + key + "/json")
    cfg = obj["HostConfig"]
    check(obj["Id"] == key and obj["State"]["Running"] and not obj["RestartCount"] and
          cfg["NetworkMode"] == "none" and cfg["ReadonlyRootfs"] and not cfg["Privileged"]
          and not cfg["Binds"] and not obj["Config"]["Tty"] and cfg["LogConfig"]["Type"] == "journald",
          "unexpected container settings")
    return obj["State"]["Pid"]


def stop(key, leaf):
    path = "/containers/" + key
    api(path + "/stop?t=5", {})
    state = api(path + "/json")["State"]
    check(state["Status"] == "exited" and state["ExitCode"] == 0 and not state["OOMKilled"], state)
    api(path, method="DELETE")
    wait(lambda: not leaf.exists(), "Docker release")
