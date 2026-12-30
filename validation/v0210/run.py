"""Run only in a clean, dedicated guest with the reviewed project and local images."""

import http.client
import ipaddress
import json
import os
import re
import socket
import struct
import subprocess
import sys
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

BASE = Path("/opt/skifflet-v0210")
CREDS = Path("/run/skifflet-v0210-credentials")
DOCKER = "/opt/reference/usr/bin/docker"
SERVICES = {"db", "cache", "api", "edge"}


def check_helper(path):
    # A glibc-linked init cannot start in a minimal musl root.
    data = path.read_bytes()
    if data[:6] != b"\x7fELF\x02\x01" or data[18:20] != b">\0":
        raise ValueError("expected Linux amd64 ELF")
    offset = struct.unpack_from("<Q", data, 32)[0]
    size, count = struct.unpack_from("<HH", data, 54)
    if not count or size != 56 or offset + count * size > len(data):
        raise ValueError("invalid program header table")
    for index in range(count):
        if struct.unpack_from("<I", data, offset + index * size)[0] == 3:
            raise ValueError("rebuild the helper statically for musl")


def command(*args, timeout=30):
    return subprocess.run(
        args, check=True, capture_output=True, text=True, timeout=timeout
    ).stdout.strip()


@contextmanager
def credentials(value):
    assert re.fullmatch(b"[0-9a-f]{64}", value)
    CREDS.mkdir(mode=0o700)
    files = {}
    try:
        for name, uid, prefix in [
            ("password", 70, b""),
            ("pgpass", 65532, b"db:5432:postgres:postgres:"),
        ]:
            parent = CREDS / (name + "-one")
            parent.mkdir(mode=0o700)
            path = parent / name
            with path.open("xb") as out:
                out.write(prefix + value + b"\n")
            files[path] = path.stat().st_ino
            os.chown(path, uid, uid)
            path.chmod(0o400)
            parent.chmod(0o555)
        yield
    finally:
        for path, inode in files.items():
            assert path.lstat().st_ino == inode
            path.unlink()
            path.parent.rmdir()
        CREDS.rmdir()


def ns(pid, *args):
    assert pid > 1
    return command(
        "nsenter",
        "-n",
        "-t",
        str(pid),
        "setpriv",
        "--reuid=65528",
        "--regid=65528",
        "--clear-groups",
        "--no-new-privs",
        *args,
        timeout=10,
    )


def invoice(port, method, path):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        c.request(method, path, headers={"Content-Length": "0"})
        r = c.getresponse()
        assert r.status == 200, r.status
        return json.loads(r.read(1024))
    finally:
        c.close()


def listeners():
    return sorted(row.split()[3] for row in command("ss", "-H", "-ltn").splitlines())


def until(fn):
    start = time.monotonic()
    while time.monotonic() - start < 55:
        result = fn()
        if result:
            return result
        time.sleep(0.3)
    raise TimeoutError("observation missing")


class Project:
    def __init__(self, docker):
        self.docker = docker
        self.file = "shop.yaml"
        self.before = listeners()
        self.volume = None
        sys.path.insert(0, str(BASE))
        from policy import check_inputs

        hashes = check_inputs()
        self.models = {}
        for f in ("shop.yaml", "next.yaml"):
            self.models[f] = json.loads(
                command(*self.cli(f), "config", "--format", "json")
            )
        self.refs = Path("refs").read_text().splitlines()
        for model in self.models.values():
            assert model["name"] == "shop" and model["services"].keys() == SERVICES
            assert {s["image"] for s in model["services"].values()} == set(self.refs)
        self.report = {
            "engine": "docker" if docker else "skifflet",
            "sha256": hashes,
            "config": self.models,
            "events": [],
        }

    def cli(self, file=None):
        return [
            DOCKER if self.docker else "./skifflet",
            "compose",
            "-f",
            file or self.file,
        ]

    def preflight(self):
        assert not any(x.endswith((":5432", ":18080")) for x in self.before)
        if self.docker:
            assert not command(DOCKER, "ps", "-aq")
            assert not command(DOCKER, "volume", "ls", "-q")
            assert set(
                command(DOCKER, "network", "ls", "--format", "{{.Name}}").split()
            ) == {"host", "none"}
            for ref in self.refs:
                assert ref in json.loads(
                    command(
                        DOCKER,
                        "image",
                        "inspect",
                        ref,
                        "--format",
                        "{{json .RepoDigests}}",
                    )
                )
        else:
            for helper in ("skifflet-init", "skifflet-net"):
                check_helper(BASE / helper)
            assert (
                self.ps()["phase"] == "down"
                and not json.loads(command("./skifflet", "volume", "ls", "--json"))[
                    "items"
                ]
            )
            for ref in self.refs:
                result = json.loads(
                    command("./skifflet", "pull", ref, "--json", timeout=90)
                )
                assert result["digest"] == ref.split("@")[1]

    def ps(self):
        return json.loads(command(*self.cli(), "ps", "--json"))

    def rows(self):
        if self.docker:
            ids = command(*self.cli(), "ps", "-aq").split()
            if not ids:
                return {}
            rows = {}
            for r in json.loads(command(DOCKER, "inspect", *ids)):
                state = r["State"]
                name = r["Config"]["Labels"]["com.docker.compose.service"]
                assert name in SERVICES and name not in rows
                ports = [
                    (b["HostIp"], int(b["HostPort"]), target)
                    for target, bs in r["NetworkSettings"]["Ports"].items()
                    for b in (bs or [])
                ]
                rows[name] = {
                    "container": r["Id"],
                    "instance": state["StartedAt"],
                    "pid": state["Pid"],
                    "image": r["Config"]["Image"],
                    "phase": state["Status"],
                    "health": state.get("Health", {}).get("Status"),
                    "ports": ports,
                }
            return rows
        result = self.ps()
        assert result["phase"] not in ("failed", "aborting"), result["phase"]
        return {r["service"]: r for r in result["items"]}

    def change(self, op, update=False, observe=False):
        extra = []
        if update:
            if not self.docker:
                prev = self.ps()
                extra = ["--expect", prev["generation"], prev["revision"]]
            self.file = "next.yaml"
        args = [*self.cli(), op]
        if op == "restart":
            args += ["cache"]
        if self.docker:
            if op == "up":
                args += ["-d", "--pull", "never"]
        else:
            args += [*extra, "--request", uuid.uuid4().hex, "--json"]
        with subprocess.Popen(
            args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
        ) as p:
            try:
                start = time.monotonic()
                if observe:
                    self.report["held"] = False
                    while time.monotonic() - start < 12:
                        rows = self.rows()
                        db = rows.get("db", {})
                        api = rows.get("api", {})
                        if (
                            db.get("phase") == "running"
                            and db.get("health") != "healthy"
                        ):
                            self.report["held"] = api.get("phase") in (
                                "held",
                                "created",
                            )
                            break
                        if db.get("health") == "healthy":
                            break
                        time.sleep(0.15)
                out, _ = p.communicate(timeout=100)
                assert p.returncode == 0 and (
                    self.docker or json.loads(out)["outcome"] == "ok"
                ), (op, p.returncode)
            finally:
                if p.poll() is None:
                    p.kill()
                    p.wait()

    def ready(self):
        rows = self.rows()
        if set(rows) == SERVICES and all(
            r["phase"] == "running" and r["health"] == "healthy" for r in rows.values()
        ):
            return rows

    def inspect(self, rows):
        if self.docker:
            for name in ("shop_back", "shop_front"):
                network = json.loads(command(DOCKER, "network", "inspect", name))[0]
                assert network["Internal"] and network["Driver"] == "bridge"
        ports = []
        controls = {}
        addresses = {}
        for name, r in rows.items():
            s = self.models[self.file]["services"][name]
            assert r["image"] == s["image"]
            if self.docker:
                pid = r["pid"]
                ports.extend((name, *b) for b in r["ports"])
            else:
                pid = int(
                    command(
                        "systemctl",
                        "show",
                        "skifflet-" + r["invocation"] + ".service",
                        "-p",
                        "MainPID",
                        "--value",
                    )
                )
                ports.extend(
                    (name, "127.0.0.1", b["port"], "8080/tcp")
                    for b in r["bindings"]
                    if b["kind"] == "loopback"
                )
            assert pid > 1
            proc = Path("/proc", str(pid))
            assert (proc / "ns/net").stat().st_ino != Path(
                "/proc/1/ns/net"
            ).stat().st_ino
            uid = int(
                re.search(
                    r"^Uid:\s+(\d+)", (proc / "status").read_text(), re.MULTILINE
                )[1]
            )
            assert uid == {"api": 65532, "db": 70, "cache": 65528, "edge": 65528}[name]
            assert re.search(
                r"^CapEff:\s+0+$", (proc / "status").read_text(), re.MULTILINE
            )
            assert "ro" in next(
                line.split()[5]
                for line in (proc / "mountinfo").read_text().splitlines()
                if line.split()[4] == "/"
            ).split(",")
            # Check the actual secret as seen by the container without reading its bytes.
            if name in ("api", "db"):
                root = proc / "root/run/secrets"
                secret = "pgpass" if name == "api" else "password"
                assert [entry.name for entry in root.iterdir()] == [secret]
                meta = (root / secret).stat()
                assert meta.st_uid == uid and meta.st_mode & 0o777 == 0o400
                assert any(
                    fields[4] in ("/run/secrets", "/run/secrets/" + secret)
                    and "ro" in fields[5].split(",")
                    for fields in (
                        line.split()
                        for line in (proc / "mountinfo").read_text().splitlines()
                    )
                )
            if name == "db":
                st = (proc / "root/data").stat()
                identity = (st.st_dev, st.st_ino)
                if self.volume is None:
                    self.volume = identity
                assert identity == self.volume
            path = (proc / "cgroup").read_text().strip().removeprefix("0::/")
            group = Path("/sys/fs/cgroup") / path
            cpu, period = map(int, (group / "cpu.max").read_text().split())
            memory = int((group / "memory.max").read_text())
            tasks = int((group / "pids.max").read_text())
            assert (
                cpu == period
                and memory == (256 if name == "db" else 96) << 20
                and tasks == 64
            )
            controls[name] = [uid, cpu / period, memory, tasks]
            for family in ("-4", "-6"):
                assert not ns(pid, "/usr/sbin/ip", family, "route", "show", "default")
            if name in ("db", "edge"):
                addresses[name] = (
                    pid,
                    ns(
                        pid,
                        "/usr/sbin/ip",
                        "-o",
                        "-4",
                        "addr",
                        "show",
                        "scope",
                        "global",
                    ),
                )
        edge = addresses["edge"][0]
        db = ipaddress.ip_interface(addresses["db"][1].split()[3]).ip
        # Use the actual private IP. A DNS failure alone is insufficient.
        code = "import socket,sys;s=socket.socket();s.settimeout(2);print(s.connect_ex((sys.argv[1],5432)))"
        denied = int(ns(edge, "/usr/bin/python3", "-I", "-c", code, str(db)))
        assert denied in (101, 113), denied
        diff = sorted(set(listeners()) - set(self.before))
        assert diff in ([], ["127.0.0.1:18080"]), diff
        assert len(ports) == len(diff)
        if ports:
            assert ports == [("edge", "127.0.0.1", 18080, "8080/tcp")]
            assert invoice(18080, "GET", "/health")["value"] == 1
        else:
            with socket.socket() as sock:
                sock.settimeout(2)
                assert sock.connect_ex(("127.0.0.1", 18080)) == 111
        return edge, {
            "bindings": diff,
            "controls": controls,
            "db_denied": True,
            "connect_errno": denied,
        }

    def step(self, label, prev, actions):
        rows = until(self.ready)
        edge, sample = self.inspect(rows)
        sample["op"] = label
        for key in ("container", "instance"):
            assert len({r[key] for r in rows.values()}) == 4
            sample[key] = sorted(
                s for s in rows if not prev or rows[s][key] != prev[s][key]
            )
        sample["invoices"] = []
        for method in actions:
            # Measure application behavior independently from host publication.
            code = "import sys;sys.path.insert(0,'.');import run,json;print(json.dumps(run.invoice(8080,sys.argv[1],'/invoices')))"
            reply = json.loads(ns(edge, "/usr/bin/python3", "-IB", "-c", code, method))
            sample["invoices"].append(reply)
        self.report["events"].append(sample)
        print(
            label,
            sample["container"],
            sample["instance"],
            sample["bindings"],
            flush=True,
        )
        return rows

    def down(self):
        self.change("down")
        if self.docker:
            assert not command(DOCKER, "ps", "-aq")
            assert set(
                command(DOCKER, "network", "ls", "--format", "{{.Name}}").split()
            ) == {"host", "none"}
            volumes = command(DOCKER, "volume", "ls", "-q").split()
        else:
            assert self.ps()["phase"] == "down"
            assert not json.loads(command("./skifflet", "ps", "--json"))["items"]
            volumes = [
                v["name"]
                for v in json.loads(command("./skifflet", "volume", "ls", "--json"))[
                    "items"
                ]
            ]
        assert "shop_database" in volumes and listeners() == self.before
        self.report["events"].append(
            {"op": "down", "idle": True, "volumes": len(volumes)}
        )

    def trial(self):
        self.preflight()
        try:
            self.change("up", observe=True)
            old = self.step("up", None, ["POST", "GET", "GET"])
            self.change("up")
            old = self.step("repeat", old, ["GET"])
            self.change("up", update=True)
            old = self.step("update", old, ["GET"])
            self.change("restart")
            old = self.step("restart", old, ["GET", "GET"])
            self.down()
            self.change("up")
            self.step("fresh", old, ["GET"])
            self.down()
        except BaseException:
            self.change("down")
            raise


if __name__ == "__main__":
    if (
        not __debug__
        or sys.argv[1:] not in (["docker"], ["skifflet"])
        or os.getuid() != 0
    ):
        raise SystemExit(
            "Specify docker or skifflet in the isolated guest with assertions enabled"
        )
    os.umask(0o077)
    os.chdir(BASE)
    command("systemd-detect-virt", "--vm")
    os.environ.clear()
    os.environ.update(
        PATH="/opt/reference/usr/bin:/usr/sbin:/usr/bin:/sbin:/bin",
        HOME="/root",
        LC_ALL="C",
    )
    value = sys.stdin.buffer.readline(66).strip()
    project = Project(sys.argv[1] == "docker")
    with credentials(value):
        project.trial()
    summary = json.dumps(project.report, sort_keys=True)
    assert value not in summary.encode()
    print(summary)
