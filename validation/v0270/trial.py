"""Exercise the unmodified Docker CLI through a real local PTY in the disposable guest."""

import fcntl
import hashlib
import http.client
import json
import os
from pathlib import Path
import pty
import select
import signal
import socket
import sys
import struct
import subprocess
import termios
import time

ROOT = Path("/opt/skifflet-v0270")
BASE = Path("/var/lib/skifflet-v0270")
HOME = "/run/skifflet-v0270-user"
ENV = {"HOME": HOME, "PATH": "/usr/bin:/bin", "DOCKER_CONFIG": HOME + "/config"}
CLI = [
    "setpriv", "--reuid=65524", "--regid=65524", "--clear-groups", "--no-new-privs",
    "./docker", "--context", "skifflet-jobs",
]
ALPINE = "alpine:3.22"
BUSYBOX = "busybox@sha256:47e8a8e752c64dd4f9135800f970f5a666ad53e2d3fea8e2fba8eea4ebe6fb1a"


def docker(*args, timeout=10):
    r = subprocess.run(CLI + list(args), env=ENV, capture_output=True, text=True, timeout=timeout)
    assert r.returncode == 0, (args[0], r.returncode, r.stderr[:150])
    return r.stdout.strip()


def inspect(name):
    return json.loads(docker("inspect", name))[0]


def running():
    r = subprocess.check_output(["./skifflet", "ps", "--json"], timeout=5)
    return json.loads(r)["items"]


def check_until(predicate, seconds=5):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if predicate():
            return
        time.sleep(0.1)
    raise AssertionError("condition timed out")


class Client:
    def __init__(self, *args):
        self.master, self.slave = pty.openpty()
        self.size(24, 80)
        self.initial = termios.tcgetattr(self.slave)
        self.proc = subprocess.Popen(
            CLI + list(args), env=ENV, stdin=self.slave, stdout=self.slave,
            stderr=self.slave, start_new_session=True,
        )
        self.buf = b""

    def size(self, h, w):
        fcntl.ioctl(self.slave, termios.TIOCSWINSZ, struct.pack("HHHH", h, w, 0, 0))

    def resize(self, h, w):
        self.size(h, w)
        self.proc.send_signal(signal.SIGWINCH)
        time.sleep(0.35)

    def expect(self, marker, timeout=8):
        end = time.monotonic() + timeout
        while marker not in self.buf:
            if time.monotonic() > end or len(self.buf) > 16384:
                raise AssertionError(("expected", marker, "client", self.proc.poll(), self.buf[-240:]))
            if select.select([self.master], [], [], 0.15)[0]:
                self.buf += os.read(self.master, 4096)
        before, self.buf = self.buf.split(marker, 1)
        return before

    def send(self, data):
        assert os.write(self.master, data) == len(data)

    def finish(self, expected, timeout=7):
        rc = self.proc.wait(timeout=timeout)
        assert rc == expected, (rc, expected)
        assert termios.tcgetattr(self.slave) == self.initial
        self.close()

    def close(self):
        if self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait(timeout=4)
        os.close(self.master)
        os.close(self.slave)


def rejected(*args):
    c = Client(*args)
    try:
        assert c.proc.wait(timeout=5) != 0
    finally:
        c.close()


def foreground():
    c = Client("run", "-it", "--name", "interactive", ALPINE, "sh")
    c.expect(b"skifflet:/$ ")
    c.send(b"tty; id -u; stty size\n")
    c.expect(b"/dev/pts/0\r\n65532\r\n24 80\r\n")
    c.resize(37, 103)
    c.send(b"stty size\n")
    c.expect(b"37 103\r\n")
    c.send(b"printf '\\033[31mSAFE\\033[0m\\n'\n")
    assert b"\x1b" not in c.expect(b"SAFE\r\n")
    c.send(b"exit 23\n")
    c.finish(23)
    assert inspect("interactive")["State"]["ExitCode"] == 23
    rejected("exec", "-it", "interactive", "sh")
    docker("rm", "interactive")
    print("run: PTY, resize, display filtering, status 23 and stopped target verified")


def status(pid):
    return dict(line.split(":", 1) for line in Path(f"/proc/{pid}/status").read_text().splitlines())


def check_ids(pid):
    info = status(pid)
    for field in ("Uid", "Gid"):
        assert info[field].split() == ["65532"] * 4
    for field in ("CapEff", "CapPrm", "CapBnd", "CapAmb", "CapInh"):
        assert int(info[field].strip(), 16) == 0
    assert info["NoNewPrivs"].strip() == "1"
    assert info["Seccomp"].strip() == "2" and int(info["Seccomp_filters"]) >= 1


def tenant():
    name = "parent"
    cid = docker("run", "-d", "--name", name, ALPINE, "sh", "-c",
                 "echo synthetic >/tmp/shared; exec sleep 20")
    [row] = running()
    invocation = row["invocation"]
    child = dict(line.split("=", 1) for line in
                 (BASE / invocation / "created").read_text().splitlines())
    main = int(child["pid"])
    group = Path("/sys/fs/cgroup/skifflet.slice", f"skifflet-{invocation}.service", "workload")

    def members():
        return set(map(int, (group / "cgroup.procs").read_text().split()))

    assert members() == {main}
    check_ids(main)
    assert int((group / "memory.max").read_text()) == 64 << 20
    assert int((group / "pids.max").read_text()) == 32
    quota, period = map(int, (group / "cpu.max").read_text().split())
    assert quota == period
    c = Client("exec", "-it", name, "sh")
    c.expect(b"skifflet-exec:$ ")
    [extra] = members() - {main}
    check_ids(extra)
    for item in ("mnt", "pid", "ipc", "net", "uts", "cgroup"):
        assert os.readlink(f"/proc/{main}/ns/{item}") == os.readlink(f"/proc/{extra}/ns/{item}")
    assert os.path.samefile(f"/proc/{main}/root", f"/proc/{extra}/root")
    c.send(b"tty; cat /tmp/shared; stty size\n")
    c.expect(b"/dev/pts/0\r\nsynthetic\r\n24 80\r\n")
    c.resize(38, 106)
    c.send(b"stty size\n")
    c.expect(b"38 106\r\n")
    sibling = Client("run", "-it", "--name", "other", BUSYBOX, "sh")
    sibling.expect(b"skifflet:/$ ")
    sibling.send(b"test ! -e /tmp/shared && echo isolated; exit 0\n")
    sibling.expect(b"\r\nisolated\r\n")
    sibling.finish(0)
    docker("rm", "other")
    rejected("exec", "-it", name, "sh")
    c.send(b"exit 31\n")
    c.finish(31)
    check_until(lambda: members() == {main})
    assert inspect(name)["Id"] == cid and inspect(name)["State"]["Running"]
    print("exec: shared root, scratch, six namespaces, budgets, restrictions and status 31 verified")
    rejected("exec", "-it", "--privileged", name, "sh")
    rejected("exec", "-it", "-u", "0", name, "sh")
    rejected("exec", "-it", name, "sh", "-c", "true")
    again = Client("exec", "-it", name, "sh")
    again.expect(b"skifflet-exec:$ ")
    again.close()
    check_until(lambda: members() == {main})
    assert running()[0]["invocation"] == invocation
    assert docker("wait", name, timeout=30) == "0"
    docker("rm", name)
    print("exec: overlapping and elevated sessions refused, disconnect preserved the main process")


def disconnect():
    c = Client("run", "-it", "--name", "lost", BUSYBOX, "sh")
    c.expect(b"skifflet:/$ ")
    c.close()
    check_until(lambda: not running(), 7)
    assert inspect("lost")["State"]["Status"] == "exited"
    docker("rm", "lost")
    assert docker("run", "--name", "batch", ALPINE, "echo", "batch-ok") == "batch-ok"
    docker("rm", "batch")
    print("run: BusyBox disconnect and non-interactive regression verified")


def probe(action, key):
    # Negative API test only. The original CLI does not expose a stale exec ID.
    assert os.getuid() == 65524
    if action == "reserve":
        path = f"containers/{key}/exec"
        payload = dict(
            User="", Privileged=False, Tty=True, ConsoleSize=[24, 80],
            AttachStdin=True, AttachStderr=True, AttachStdout=True, DetachKeys="",
            Env=None, WorkingDir="", Cmd=["sh"],
        )
    else:
        path = f"exec/{key}/start"
        payload = dict(Detach=False, Tty=True, ConsoleSize=[24, 80])
    headers = {"Content-Type": "application/json"}
    if action == "stale":
        headers.update(Connection="Upgrade", Upgrade="tcp")
    with socket.socket(socket.AF_UNIX) as peer:
        peer.settimeout(4)
        peer.connect("/run/skifflet-v0270-standalone/api.sock")
        client = http.client.HTTPConnection("localhost")
        client.sock = peer
        client.request("POST", "/v1.56/" + path, json.dumps(payload), headers)
        reply = client.getresponse()
        if action == "reserve":
            assert reply.status == 201, reply.status
            print(json.load(reply)["Id"])
        else:
            assert reply.status in (403, 404, 409), reply.status


def stale():
    def request(action, key):
        return subprocess.check_output(
            CLI[:CLI.index("./docker")] + ["/usr/bin/python3", "-IB", "trial.py", action, key],
            text=True, env=ENV, timeout=6,
        ).strip()

    old = docker("run", "-d", "--name", "reuse", ALPINE, "sleep", "4")
    ticket = request("reserve", old)
    assert len(ticket) == 64
    assert docker("wait", old) == "0"
    docker("rm", old)
    new = docker("run", "-d", "--name", "reuse", ALPINE, "sleep", "3")
    assert old != new
    request("stale", ticket)
    assert docker("wait", new) == "0"
    docker("rm", new)
    print("Retired exec ID rejected after name reuse")


def deadline():
    start = time.monotonic()
    c = Client("run", "-it", "--name", "deadline", ALPINE, "sh")
    c.expect(b"skifflet:/$ ")
    code = c.proc.wait(timeout=70)
    elapsed = time.monotonic() - start
    assert 58 <= elapsed <= 70
    c.finish(code)
    assert inspect("deadline")["State"]["ExitCode"] == code
    docker("rm", "deadline")
    print("run: idle deadline verified", round(elapsed, 1), "seconds, exit", code)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions are required")
    if len(sys.argv) == 3 and sys.argv[1] in ("reserve", "stale"):
        probe(*sys.argv[1:])
        raise SystemExit(0)
    assert os.getuid() == 0
    os.chdir(ROOT)
    subprocess.run(["systemd-detect-virt", "--quiet", "--vm"], check=True)
    assert not Path("/run/docker.sock").exists()
    assert hashlib.sha256(Path("docker").read_bytes()).hexdigest() == (
        "be24a4c6ba82b1db4f53bc34adc778bbeae12ab3b5bdaeab7d15846c0e5976bc"
    )
    assert docker("version", "--format", "{{.Client.Version}} {{.Server.Version}}") == (
        "29.9.3 0.27.0-dev.1"
    )
    assert not running() and not docker("ps", "-aq")
    foreground()
    tenant()
    disconnect()
    stale()
    deadline()
    assert not running() and not docker("ps", "-aq")
