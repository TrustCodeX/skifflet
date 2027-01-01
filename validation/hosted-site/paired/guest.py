"""Run only on a disposable guest with a fresh private /trial disk."""

import concurrent.futures
import errno
import http.client
import http.server
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path

BASE = Path("/opt/skifflet-v0380")
STATE = Path("/var/lib/skifflet-v0380")
UNIT = "skifflet-v0380.service"


def run(*args, timeout=40):
    return subprocess.check_output(args, text=True, timeout=timeout).strip()


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def cli(*args):
    result = subprocess.run(
        [BASE / "skifflet", *args, "--json"],
        check=False,
        capture_output=True,
        text=True,
        timeout=85,
    )
    if result.returncode:
        raise RuntimeError((args[0], result.stdout[:260], result.stderr[:260]))
    value = json.loads(result.stdout)
    require(value.get("outcome") == "ok", str(value)[:300])
    return value


def get(path="/", host="127.0.0.1", port=18080, timeout=5):
    conn = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        conn.request("GET", path)
        response = conn.getresponse()
        require(response.status == 200, "HTTP failure")
        return response.read(512).decode()
    finally:
        conn.close()


def change(role, op):
    return cli(
        "compose",
        "-f",
        role + "/site.yaml",
        op,
        "--request",
        op + "-" + str(uuid.uuid4()),
    )


def start(side, role):
    config = Path(role) / "hub.json"
    ref = json.loads(config.read_bytes())["hosted_site"]["image"]
    run("mount", "--bind", tempfile.mkdtemp(dir="/trial"), STATE)
    run("install", "-m0444", config, BASE / "hub.json")
    blobs = BASE / "blobs"
    blobs.mkdir(mode=0o755, exist_ok=True)
    blobs.chmod(0o755)
    for f in (Path(role) / "blobs").iterdir():
        run("install", "-m0444", f, blobs / f.name)
    run("systemctl", "start", UNIT)
    for _ in range(80):
        if Path("/run/skifflet-v0380/api.sock").is_socket():
            break
        time.sleep(0.2)
    require(not cli("images")["items"], "foreign inventory")
    cli("pull", ref)
    items = cli("images")["items"]
    require(
        len(items) == 1 and items[0]["digest"] == ref.split("@")[1], "unexpected image"
    )
    print("S84-pinned", side, role)
    data = change(role, "up")
    require(data["project"] == "sample" + side, "project identity")
    for _ in range(40):
        try:
            if get() == side + "-" + role:
                break
        except OSError:
            pass
        time.sleep(0.25)
    require(get() == side + "-" + role, "content mismatch")
    print("S84-serving", side, role)


def stop(role):
    change(role, "down")
    run("systemctl", "stop", UNIT)
    run("umount", STATE)


def emit(kind, **fields):
    print("S84-json", json.dumps(dict(kind=kind, **fields), sort_keys=True), flush=True)


def snapshot(side, role):
    items = cli("catalog", "--project", "sample" + side)["items"]
    require(len(items) == 1, "scope")
    item = items[0]
    require(
        item["project"] == "sample" + side
        and item["service"] == "web"
        and item["live_instance"],
        "catalog",
    )
    ref = json.loads((Path(role) / "hub.json").read_bytes())["hosted_site"]["image"]
    require(item["image_digest"] == ref.split("@")[1], "manifest")
    invocation = item["invocation"]
    leaf = (
        Path("/sys/fs/cgroup/skifflet.slice")
        / ("skifflet-" + invocation + ".service")
        / "workload"
    )
    for key, val in (
        ("memory.max", "67108864"),
        ("cpu.max", "50000 100000"),
        ("pids.max", "32"),
    ):
        require((leaf / key).read_text().strip() == val, key)
    pid = (leaf / "cgroup.procs").read_text().split()
    require(len(pid) == 1, "unexpected tasks")
    proc = Path("/proc") / pid[0]
    status = dict(
        line.split(":", 1) for line in (proc / "status").read_text().splitlines()
    )
    for key in ("Uid", "Gid"):
        require(status[key].split() == ["65532"] * 4, key)
    require(
        status["NoNewPrivs"].strip() == "1" and status["Seccomp"].strip() == "2",
        "process filters",
    )
    require(int(status["CapEff"], 16) == 0, "capabilities")
    for ns in ("pid", "mnt", "net", "ipc", "uts"):
        require(not os.path.samefile(proc / "ns" / ns, Path("/proc/1/ns") / ns), ns)
    require(
        (proc / "environ").read_bytes().split(b"\0")[:-1] == [b"PATH=/"], "environment"
    )
    return leaf, item["live_instance"], pid[0], (proc / "stat").read_text().split()[21]


class Status(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path != "/":
            self.send_error(404)
            return
        body = str(self.server.progress).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class Pair:
    # The private control plane carries only monotonically increasing barrier numbers.
    def __init__(self, side):
        self.peer = "192.0.2.2" if side == "a" else "192.0.2.1"
        self.server = http.server.HTTPServer(("0.0.0.0", 18101), Status)
        self.server.progress = 0
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def meet(self, n):
        self.server.progress = n
        deadline = time.monotonic() + 72
        while time.monotonic() < deadline:
            try:
                if int(get(host=self.peer, port=18101, timeout=2)) >= n:
                    return
            except OSError:
                pass
            time.sleep(0.2)
        raise RuntimeError("barrier timeout")


def counter(leaf, filename, field):
    return int(
        dict(row.split() for row in (leaf / filename).read_text().splitlines())[field]
    )


def watch(side, key, identity):
    latencies = []
    begin = time.monotonic()
    for i in range(135 if key.endswith("-memory") else 121):
        time.sleep(max(0, begin + i - time.monotonic()))
        sent = time.monotonic()
        require(sent - begin - i < 1, "missed sample")
        require(get() == side + "-static", "wrong neighbor content")
        latency = time.monotonic() - sent
        require(latency < 5, "slow response")
        latencies.append(round(latency * 1000, 3))
    require(snapshot(side, "static") == identity, "neighbor replaced")
    emit(
        "neighbor",
        case=key,
        side=side,
        elapsed=time.monotonic() - begin,
        samples=len(latencies),
        maximum_ms=max(latencies),
        latencies=latencies,
    )


def fill(kind):
    # A separate disposable guest filesystem. Never write to the site or parent disk directly.
    directory = Path(tempfile.mkdtemp(dir="/trial"))
    image = directory / "scratch"
    target = directory / "mount"
    target.mkdir()
    with image.open("xb") as f:
        f.truncate(24 << 20)
    run("mkfs.ext4", "-q", "-b", "4096", "-N", "256", "-m", "0", image)
    run("mount", "-o", "loop,nodev,nosuid,noexec,nodelalloc", image, target)
    try:
        require(
            os.path.ismount(target)
            and os.stat(target).st_dev != os.stat(directory).st_dev,
            "scratch mount",
        )
        device = Path(run("findmnt", "-no", "SOURCE", target))
        require(
            device.parent == Path("/dev")
            and device.name.startswith("loop")
            and device.name[4:].isdigit(),
            "loop device",
        )
        backing = Path("/sys/block") / device.name / "loop/backing_file"
        require(
            os.path.samefile(backing.read_text().strip(), image), "loop backing file"
        )
        # Release ext4's small metadata reserve on this disposable loop only.
        reserve = Path("/sys/fs/ext4") / device.name / "reserved_clusters"
        reserve.write_text("0")
        require(int(reserve.read_text()) == 0, "scratch reserve")
        failure = None
        try:
            if kind == "blocks":
                with (target / "data").open("xb", buffering=0) as out:
                    for _ in range(6145):
                        require(out.write(bytes(4096)) == 4096, "short write")
                        os.fsync(out.fileno())
            else:
                for n in range(512):
                    (target / str(n)).touch(exist_ok=False)
        except OSError as error:
            failure = error.errno
        stat = os.statvfs(target)
        limited = failure == errno.ENOSPC and (
            (stat.f_bavail == 0 and stat.f_favail > 0)
            if kind == "blocks"
            else (stat.f_favail == 0 and stat.f_bavail > 0)
        )
        result = {
            "limited": limited,
            "errno": failure,
            "blocks": stat.f_bavail,
            "inodes": stat.f_favail,
        }
        require(limited, str(result))
        time.sleep(127)
        return result
    finally:
        run("umount", target)
        image.unlink()


def io_pressure():
    # Verify the kernel accepted the cap before using a fixed-size ring file.
    directory = Path(tempfile.mkdtemp(dir="/trial"))
    file = directory / "ring"
    command = [
        "systemd-run",
        "--pipe",
        "--wait",
        "--collect",
        "--quiet",
        "-p",
        "IOWriteBandwidthMax=/dev/sda 1000000",
        "-p",
        "RuntimeMaxSec=147",
        "-p",
        "TasksMax=8",
        "-p",
        "MemoryMax=64M",
        "-p",
        "CPUQuota=50%",
        "-p",
        "PrivateNetwork=yes",
        "-p",
        "NoNewPrivileges=yes",
        "python3",
        "-I",
        "-u",
        "-c",
        IO_WRITER,
        str(file),
    ]
    result = json.loads(run(*command, timeout=155))
    if file.exists():
        file.unlink()
    return result


IO_WRITER = """
import json,os,sys,time,subprocess
from pathlib import Path
cg=Path('/sys/fs/cgroup')/Path('/proc/self/cgroup').read_text().strip().split('::')[1].lstrip('/')
limit=(cg/'io.max').read_text() if (cg/'io.max').exists() else ''
enabled=any(row.split()[0]=='8:0' and 'wbps=1000000' in row.split() for row in limit.splitlines())
begin=time.monotonic()
count=0
if enabled:
    while time.monotonic()-begin<126 and count<34:
        subprocess.run(['dd','if=/dev/zero','of='+sys.argv[1],'bs=256K','count=16','oflag=direct','status=none'],check=True,timeout=16)
        count+=1
elapsed=time.monotonic()-begin
print(json.dumps(dict(limited=enabled and elapsed>=126 and 1<=count<=34,configured=enabled,seconds=elapsed,written=count*4194304)))
"""


def exercise(kind, leaf):
    if kind in ("blocks", "inodes"):
        return fill(kind)
    if kind == "io":
        return io_pressure()
    path, field, reply = {
        "cpu": ("cpu.stat", "nr_throttled", "busy"),
        "tasks": ("pids.events", "max", "capped"),
        "memory": ("memory.events", "oom_kill", "oom"),
    }[kind]
    before = counter(leaf, path, field)
    require(get("/" + kind) == "accepted", "action start")
    time.sleep(3)
    tasks = int((leaf / "pids.current").read_text())
    memory = int((leaf / "memory.current").read_text())
    time.sleep(127)
    response = get("/result")
    events = counter(leaf, path, field) - before
    return {
        "limited": response == reply and events > 0,
        "events": events,
        "response": response,
        "tasks": tasks,
        "memory": memory,
    }


CASES = ("blocks", "io", "inodes", "memory", "tasks", "cpu")


def trial(side):
    require(
        side in ("a", "b") and run("findmnt", "-no", "FSTYPE", "/trial") == "ext4",
        "trial disk",
    )
    pair = Pair(side)
    for name in ("site84-file", "site84-secret"):
        (Path("/run") / name).write_text("synthetic-" + side)
    # Use a non-secret positive control for the management plane and the private peer.
    fd = os.memfd_create("synthetic-site84")
    marker_bytes = ("memory-" + side).encode()
    os.write(fd, marker_bytes)
    memory_file = Path("/run/site84-memory")
    memory_file.symlink_to(f"/proc/{os.getpid()}/fd/{fd}")
    require(memory_file.read_bytes() == marker_bytes, "memory file control")
    for phase, hot in enumerate(("a", "b")):
        role = "diagnostic" if hot == side else "static"
        start(side, role)
        identity = snapshot(side, role)
        step = phase * 100
        pair.meet(step + 1)
        require(
            get(port=18101).isdigit() and get(host=pair.peer, port=18101).isdigit(),
            "control listener",
        )
        require(
            all(
                (Path("/run") / name).read_bytes()
                for name in ("site84-file", "site84-secret", "site84-memory")
            ),
            "control file",
        )
        require(
            get("/check") == ("isolated" if side == hot else "unsupported"), "canary"
        )
        emit("isolation", side=side, role=role, controls=True)
        for i, kind in enumerate(CASES):
            marker = step + i * 4 + 2
            pair.meet(marker)
            key = hot + "-" + kind
            print("S84-case", side, key)
            if side == hot:
                with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                    begin = time.monotonic()
                    task = pool.submit(exercise, kind, identity[0])
                    time.sleep(2)
                    if task.done():
                        raise RuntimeError(("early pressure exit", task.result()))
                    pair.meet(marker + 1)
                    result = task.result(timeout=156)
                    elapsed = time.monotonic() - begin
                    emit("pressure", side=side, case=key, elapsed=elapsed, **result)
                    require(
                        result["limited"] and 124 < elapsed < 160,
                        "pressure not demonstrated",
                    )
            else:
                pair.meet(marker + 1)
                watch(side, key, identity)
            pair.meet(marker + 2)
        stop(role)
        pair.meet(step + 80)
    os.close(fd)
    # Allow the other guest to observe the final barrier.
    time.sleep(3)


if __name__ == "__main__":
    try:
        trial(sys.argv[1])
    except Exception:
        print("S84-ABORT", flush=True)
        raise
