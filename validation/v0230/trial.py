"""Run only on the dedicated Linux v0.23 guest after operator setup."""

import hashlib
import json
import os
import select
import socket
import subprocess
import sys
import time
import uuid
from pathlib import Path

ROOT = Path("/opt/skifflet-v0230")
CLIENT = "/run/skifflet-v0230-client"
HTTP = "/run/skifflet-v0230-docker/api.sock"
NATIVE = "/run/skifflet-v0230-reader/inventory.sock"
ADAPTER = "skifflet-v0230-docker.service"
READER = [
    "setpriv",
    "--reuid=65526",
    "--regid=65526",
    "--clear-groups",
    "--no-new-privs",
]
ENV = {
    "HOME": CLIENT,
    "DOCKER_CONFIG": CLIENT + "/config",
    "PATH": "/usr/bin:/bin",
    "LC_ALL": "C",
}
CONTEXT = ["./docker", "--context", "skifflet"]
PROJECT = "inventory.yaml"


def call(*args, reader=False, fail=False):
    p = subprocess.run(
        [*(READER if reader else []), *args],
        capture_output=True,
        check=False,
        text=True,
        env=ENV if reader else None,
        timeout=75,
    )
    assert (p.returncode != 0) == fail, (args[0], p.returncode, p.stderr[:180])
    if fail:
        if args[: len(CONTEXT) + 1] == (*CONTEXT, "inspect"):
            assert json.loads(p.stdout) == []
        else:
            assert not p.stdout.strip()
        return p.stderr
    return p.stdout.strip()


def docker(*args, fail=False):
    return call(*CONTEXT, *args, reader=True, fail=fail)


def compose(action, *args, file=PROJECT):
    extra = [] if action == "ps" else ["--request", uuid.uuid4().hex]
    result = json.loads(
        call("./skifflet", "compose", "-f", file, action, *args, *extra, "--json")
    )
    assert result["outcome"] == "ok"
    return result


def context():
    assert call("./docker", "context", "show", reader=True) == "default"
    for name, path in [("default", "/var/run/docker.sock"), ("skifflet", HTTP)]:
        detail = json.loads(call("./docker", "context", "inspect", name, reader=True))[
            0
        ]
        assert detail["Endpoints"]["docker"]["Host"] == "unix://" + path
    assert not Path("/run/docker.sock").exists()
    assert "docker.sock" in call("./docker", "ps", reader=True, fail=True)


def native(file):
    for _ in range(60):
        r = compose("ps", file=file)
        if r["phase"] == "stopped" or (
            r["phase"] == "running"
            and all(i["health"] == "healthy" for i in r["items"])
        ):
            return {i["service"]: i for i in r["items"]}
        time.sleep(0.2)
    raise TimeoutError("project did not settle")


def observe(file=PROJECT, stopped=False):
    rows = native(file)
    assert set(rows) == {"cache", "queue"}
    text = docker("ps", "-a", "--format", "json", "--no-trunc")
    assert "--maxclients" not in text and "/scratch" not in text
    data = [json.loads(line) for line in text.splitlines()]
    assert len(data) == 2
    ids = {}
    for item in data:
        service = item["Names"].removeprefix("inventory-").removesuffix("-1")
        row = rows[service]
        assert item["Names"] == f"inventory-{service}-1"
        digest = hashlib.sha256(
            ("skifflet:container:" + row["container"]).encode()
        ).hexdigest()
        assert item["ID"] == digest and item["Image"] == row["image"]
        assert item["Command"] == '"/usr/local/bin/redis-server"' and not item["Ports"]
        assert item["CreatedAt"] and "1970-" not in item["CreatedAt"]
        if stopped:
            assert (
                item["State"] == "exited"
                and item["Status"] == f"Exited ({row['exit']})"
            )
        else:
            assert item["State"] == "running" and item["HealthStatus"] == "healthy"
        ids[service] = (digest, item["CreatedAt"], row["invocation"])
    assert set(ids) == set(rows)
    assert set(docker("ps", "-q").splitlines()) == (
        {i[0][:12] for i in ids.values()} if not stopped else set()
    )
    return ids


def deny_peer(path):
    # Root can traverse DAC, but is deliberately outside the reader grant.
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(3)
        sock.connect(path)
        try:
            if path == HTTP:
                sock.sendall(b"GET /containers/json HTTP/1.1\r\nHost: local\r\n\r\n")
            assert sock.recv(1) == b""
        except (BrokenPipeError, ConnectionResetError):
            pass


def boundaries():
    pid = call("systemctl", "show", ADAPTER, "-p", "MainPID", "--value")
    status = Path("/proc", pid, "status").read_text()
    assert "Uid:\t65526\t65526\t65526\t65526" in status
    assert "CapEff:\t0000000000000000" in status and "NoNewPrivs:\t1" in status
    for path in (NATIVE, NATIVE.replace("inventory.sock", "logs.sock"), HTTP):
        deny_peer(path)
    for path in ["/run/skifflet-v0230/api.sock", "/var/lib/skifflet-v0230/ledger.db"]:
        call("test", "-r", path, reader=True, fail=True)
    call(
        "/usr/bin/python3",
        "-I",
        "-c",
        r"""
import select
import socket
for line, status in [
    ("GET /v1.55/containers/json",400),
    ("GET /v1.57/containers/json",400),
    ("GET /v1.56/containers/json?all=1&all=0",400),
    ("GET /v1.56/containers/json?filters=%GG",400),
    ("GET /v1.56/info",404),
    ("GET /v1.56/containers/unknown/json",404),
    ("GET /v1.56/containers/cache/stats?stream=true&stream=false",400),
    ("GET /v1.56/containers/cache/logs?stdout=1&follow=1",400),
    ("POST /v1.56/volumes/create",405),
    ("POST /v1.56/containers/create",405),
    ("DELETE /v1.56/containers/unknown",405),
]:
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(3)
        sock.connect("/run/skifflet-v0230-docker/api.sock")
        sock.sendall((line+" HTTP/1.1\r\nHost: local\r\n\r\n").encode())
        assert int(sock.makefile("rb").readline().split()[1])==status
""",
        reader=True,
    )
    print("Checked peer credentials, restricted resources, errors and denied writes.")


def objects(*args):
    return [json.loads(row) for row in docker(*args, "--format", "json").splitlines()]


def resources(ids, file=PROJECT, stopped=False):
    members = native(file)
    [image] = objects("images", "--digests", "--no-trunc")
    assert image["Containers"] == "2" and image["Tag"] == "<none>"
    assert (
        image["ID"]
        == "sha256:222c8145b65b5950213bca36d94382638e2be5b4abcc11e448acb8c9a490a337"
    )
    assert image["Size"] == "9.9MB"
    assert members["cache"]["image"] in docker("images")
    [net] = objects("network", "ls", "--no-trunc")
    assert net["Name"] == "inventory_back" and net["Internal"] == "true"
    assert net["Driver"] == "bridge" and net["Scope"] == "local"
    [vol] = objects("volume", "ls")
    assert vol["Name"] == "inventory_data" and not vol["Mountpoint"]
    for key, row in members.items():
        identifier = ids[key][0]
        name = f"inventory-{key}-1"
        raw = docker("inspect", name)
        for denied in (
            "--maxclients",
            "/var/",
            "/opt/",
            "/scratch",
            row["invocation"],
            '"Env"',
            '"Args"',
            '"Source"',
        ):
            assert denied not in raw
        [detail] = json.loads(raw)
        assert detail["Id"] == identifier and detail["Name"] == "/" + name
        assert docker("inspect", "--format", "{{.Id}}", identifier[:12]) == identifier
        assert detail["Image"] == image["ID"]
        assert (
            detail["Config"]["Image"]
            == row["image"]
            == image["Repository"] + "@" + image["Digest"]
        )
        assert detail["Config"]["User"] == "65528:65528"
        limits = detail["HostConfig"]
        assert limits["Memory"] == 64 * 1024**2 and limits["PidsLimit"] == 32
        assert limits["NanoCpus"] == 10**9 and limits["ReadonlyRootfs"]
        endpoint = detail["NetworkSettings"]["Networks"][net["Name"]]
        assert endpoint["NetworkID"] == net["ID"]
        assert detail["State"]["Running"] == (not stopped)
        if stopped:
            assert detail["State"]["ExitCode"] == row["exit"]
            assert not endpoint["IPAddress"]
        else:
            assert detail["State"]["Health"]["Status"] == "healthy"
            assert endpoint["IPAddress"] == row["address"]
        if key == "cache":
            [mount] = detail["Mounts"]
            assert mount["RW"] and mount["Name"] == vol["Name"]
            assert mount["Destination"] == "/data"
        else:
            assert detail["Mounts"] == []
        lines = docker("logs", identifier).splitlines()
        assert lines[:2] == ["Server initialized", "Ready to accept connections tcp"]
        assert not set(lines[2:]) - {
            "User requested shutdown...",
            "Redis is now ready to exit, bye bye...",
        }
        assert docker("logs", "--tail", "1", name) == lines[-1]
    return members["cache"]["storage"]["volumes"][0]["id"]


def stats(ids):
    rows = objects("stats", "--no-stream")
    assert len(rows) == 2 and {r["Container"] for r in rows} == {
        v[0] for v in ids.values()
    }
    for row in rows:
        key = row["Name"].split("-")[1]
        invocation = ids[key][2]
        root = Path(
            "/sys/fs/cgroup/skifflet.slice",
            f"skifflet-{invocation}.service",
            "workload",
        )

        def counter(name, root=root):
            return int((root / name).read_text().strip())

        assert counter("memory.max") == 64 * 1024**2
        assert row["MemUsage"].endswith("/ 64MiB")
        used = float(row["MemUsage"].split("MiB")[0])
        assert used > 0 and abs(used - counter("memory.current") / 1024**2) < 4
        assert 0 < int(row["PIDs"]) <= counter("pids.max") == 32
        assert abs(int(row["PIDs"]) - counter("pids.current")) <= 2
        assert float(row["CPUPerc"].rstrip("%")) >= 0
        assert row["NetIO"] != "0B / 0B"
    print(
        "CPU, memory, tasks and network observed. Cross-checked memory and task counts against cgroup v2."
    )


def cancel():
    pid = call("systemctl", "show", ADAPTER, "-p", "MainPID", "--value")
    tasks = Path("/proc", pid, "task")
    with subprocess.Popen(
        [*READER, *CONTEXT, "stats", "--format", "json"],
        env=ENV,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ) as p:
        try:
            data = b""
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                if select.select([p.stdout], [], [], 0.3)[0]:
                    chunk = os.read(p.stdout.fileno(), 8192)
                    assert chunk
                    data += chunk
                    if all(
                        data.count(x) >= 2
                        for x in [b"inventory-cache-1", b"inventory-queue-1"]
                    ):
                        break
            else:
                raise TimeoutError(f"missing live stats after {len(data)} bytes")
            assert 4 <= len(list(tasks.iterdir())) <= 9
        finally:
            p.terminate()
            try:
                p.wait(timeout=3)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()
    for _ in range(40):
        if len(list(tasks.iterdir())) == 1:
            print("Cancelled a live two-member stats session and released all workers.")
            return
        time.sleep(0.1)
    raise TimeoutError("reader did not drain")


def detached():
    assert not docker("ps", "-aq")
    assert not docker("images", "-q")
    assert not docker("network", "ls", "-q")


def trial():
    context()
    version = json.loads(docker("version", "--format", "{{json .}}"))
    assert version["Client"]["Version"] == "29.9.3"
    server = version["Server"]
    assert (
        server["Version"] == "0.23.0-dev.1"
        and server["ApiVersion"] == server["MinAPIVersion"] == "1.56"
    )
    assert compose("ps")["phase"] == "down"
    detached()
    assert not docker("volume", "ls", "-q")
    current = PROJECT
    try:
        compose("up")
        initial = observe()
        volume = resources(initial)
        stats(initial)
        cancel()
        assert "unsupported" in docker(
            "logs", "--follow", "inventory-cache-1", fail=True
        )
        print(
            "Inspected both services, one image, one network, one named volume and bounded logs."
        )
        table = docker("ps")
        assert "CONTAINER ID" in table and all(
            x[0][:12] in table for x in initial.values()
        )
        print(
            "Original Docker CLI negotiated API 1.56 and listed both healthy services."
        )

        def select(*filters):
            return docker(
                "ps",
                "-aq",
                "--no-trunc",
                *(part for f in filters for part in ("--filter", f)),
            ).splitlines()

        cache = initial["cache"][0]
        assert select("name=cache", "status=running") == [cache]
        assert select("id=" + cache[:12]) == [cache]
        assert select(
            "label=com.docker.compose.project=inventory",
            "label=com.docker.compose.service=cache",
        ) == [cache]
        assert not select("label=com.docker.compose.project=another")
        assert not select("status=exited")
        for opt in [
            ("--size",),
            ("--format", "{{json .}}"),
            ("--filter", "volume=unavailable"),
        ]:
            assert "unsupported list options" in docker("ps", *opt, fail=True)
        boundaries()
        assert observe() == initial
        call("systemctl", "restart", ADAPTER)
        for _ in range(50):
            if (
                call("systemctl", "show", ADAPTER, "-p", "ActiveState", "--value")
                == "active"
            ):
                time.sleep(0.2)
                break
            time.sleep(0.1)
        assert observe() == initial
        print("Filters and adapter restart preserved the native inventory.")
        compose("restart", "cache")
        restarted = observe()
        assert initial["queue"] == restarted["queue"]
        assert (
            initial["cache"][:2] == restarted["cache"][:2]
            and initial["cache"][2] != restarted["cache"][2]
        )
        assert resources(restarted) == volume
        stats(restarted)
        compose("stop")
        stopped = observe(stopped=True)
        assert resources(stopped, stopped=True) == volume
        assert stopped == restarted and len(select("status=exited")) == 2
        compose("up")
        resumed = observe()
        assert all(
            resumed[k][:2] == initial[k][:2] and resumed[k][2] != stopped[k][2]
            for k in initial
        )
        state = compose("ps")
        compose(
            "up", "--expect", state["generation"], state["revision"], file="next.yaml"
        )
        current = "next.yaml"
        updated = observe("next.yaml")
        assert updated["queue"] == resumed["queue"] and updated["cache"][0] != cache
        assert not select("id=" + cache)
        assert resources(updated, "next.yaml") == volume
        assert "unknown or ambiguous" in docker(
            "inspect", "--type", "container", cache, fail=True
        )
        docker("logs", cache, fail=True)
        stats(updated)
        print(
            "Stable IDs across restart and resume. Only the replaced cache acquired a new ID."
        )
        compose("down", file="next.yaml")
        detached()
        assert docker("volume", "ls", "-q") == "inventory_data"
        assert (
            json.loads(
                call("./skifflet", "volume", "inspect", "inventory_data", "--json")
            )["id"]
            == volume
        )
        assert json.loads(
            call(
                "./skifflet", "volume", "rm", "inventory_data", "--id", volume, "--json"
            )
        )["removed"]
        assert not docker("volume", "ls", "-q")
        print(
            "Retained volume survived down. Removed only the confirmed test identity."
        )
        context()
    finally:
        if compose("ps", file=current)["phase"] != "down":
            compose("down", file=current)


if __name__ == "__main__":
    if not __debug__ or os.getuid() != 0 or len(sys.argv) != 1:
        raise SystemExit("Run with assertions as root on the dedicated guest")
    os.chdir(ROOT)
    call("systemd-detect-virt", "--vm")
    assert (
        hashlib.sha256(Path("docker").read_bytes()).hexdigest()
        == "be24a4c6ba82b1db4f53bc34adc778bbeae12ab3b5bdaeab7d15846c0e5976bc"
    )
    trial()
    print("Empty inventory, default context and teardown verified.")
