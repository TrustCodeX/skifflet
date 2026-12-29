"""ADR 0044 Compose checks. Only run in a fresh, disposable amd64 guest."""

import hashlib
import http.client
import json
import os
import signal
import socket
import sqlite3
import subprocess
import tempfile
import time
from pathlib import Path

BIN = Path("/opt/skifflet-v060")
STATE = Path("/var/lib/skifflet-v060")
UNIT = "skifflet-v060.service"
SOCK = Path("/run/skifflet-v060/api.sock")


def cli(*args, outcome="ok"):
    proc = subprocess.run(
        [BIN / "skifflet", *args, "--json"],
        check=False,
        capture_output=True,
        text=True,
        timeout=26,
        cwd=BIN,
    )
    assert proc.stdout, (args, proc.stderr)
    reply = json.loads(proc.stdout)
    assert reply["outcome"] == outcome and reply["version"] == [0, 2], (args, reply)
    assert proc.returncode == (0 if outcome in ("ok", "accepted", "complete") else 1)
    return reply


def until(check):
    end = time.monotonic() + 15
    while time.monotonic() < end:
        if check():
            return
        time.sleep(0.06)
    raise TimeoutError("Expected observation missing")


def start():
    props = [
        "Type=exec",
        "RuntimeDirectory=skifflet-v060",
        "RuntimeDirectoryMode=0700",
        "StateDirectory=skifflet-v060",
        "StateDirectoryMode=0700",
        "UMask=0077",
        "LimitCORE=0",
        "MemoryMax=192M",
        "TasksMax=48",
        "Restart=no",
        "IPAddressDeny=any",
        "IPAddressAllow=127.0.0.1/32 10.42.0.0/24",
    ]
    subprocess.run(
        [
            "systemd-run",
            "--quiet",
            "--collect",
            "--unit",
            UNIT,
            "--setenv=SKIFFLET_OFFLINE=1",
            *["-p" + p for p in props],
            BIN / "skifflet-engine",
            "controller",
        ],
        check=True,
        timeout=12,
    )
    until(SOCK.is_socket)
    return cli("info")["session"]


def stop():
    subprocess.run(["systemctl", "stop", UNIT], check=True, timeout=12)
    until(lambda: not SOCK.exists())


def check_guest():
    if not __debug__ or os.getuid() != 0 or os.uname().machine != "x86_64":
        raise SystemExit("Run with assertions as root in the disposable guest")
    subprocess.run(["systemd-detect-virt", "--vm", "--quiet"], check=True)
    assert not SOCK.exists()
    assert len(Path("/proc/swaps").read_text().splitlines()) == 1
    # Startup watchdogs expire independently after the workload exits.
    until(no_units)


def no_units():
    return not subprocess.check_output(
        [
            "systemctl",
            "list-units",
            "--no-legend",
            "skifflet*.service",
            "s8d*.timer",
            "s8d*.service",
        ]
    ).strip()


LOCAL = ("127.0.0.1", 18080)


def output(*args):
    return subprocess.check_output(args, text=True, timeout=5).strip()


def listeners():
    return output("ss", "-H", "-ltn", "sport = :18080")


def private():
    assert not listeners()
    try:
        with socket.create_connection(LOCAL, timeout=0.5):
            raise AssertionError("unexpected guest route")
    except ConnectionRefusedError:
        pass


def snapshot():
    return (
        output("ip", "-o", "link"),
        output("ip", "route"),
        output("ip", "-6", "route"),
        hashlib.sha256(output("nft", "list", "ruleset").encode()).hexdigest(),
        sorted(output("lsns", "-n", "-t", "net", "-o", "NS").split()),
    )


def idle():
    for proc in Path("/proc").glob("[0-9]*"):
        try:
            assert proc.stat().st_uid not in (65530, 65531, 65532)
        except FileNotFoundError:
            pass


def compose(*args, **kw):
    return cli("compose", *args, **kw)


def db():
    return sqlite3.connect(f"file:{STATE}/ledger.db?mode=ro", uri=True)


def pair():
    view = compose("ps")
    assert view["phase"] == "running", view
    rows = view["items"]
    assert [r["service"] for r in rows] == ["redis", "nginx"]
    assert rows[0]["published"] is None and rows[1]["published"] == "127.0.0.1:18080"
    assert [line.split()[3] for line in listeners().splitlines()] == ["127.0.0.1:18080"]
    assert not output("ss", "-H", "-ltn", "sport = :6379")
    proofs = []
    for row in rows:
        assert (
            row["phase"] == "running" and row["instance"] and row["health"] == "healthy"
        )
        token = row["invocation"]
        proof = json.loads((STATE / token / "verified-network").read_text())
        assert json.loads((STATE / token / "verified-limits").read_text()) == {
            "memory.max": "67108864",
            "pids.max": "32",
            "cpu.max": "50000 100000",
        }
        pid = output(
            "systemctl", "show", f"skifflet-{token}.service", "-p", "MainPID", "--value"
        )
        proc = Path("/proc") / pid
        assert proof["net"] == (proc / "ns/net").stat().st_ino
        flags = dict(
            line.split(":", 1) for line in (proc / "status").read_text().splitlines()
        )
        assert (
            flags["Uid"].split() == ["65532"] * 4
            and flags["Gid"].split() == ["65532"] * 4
        )
        assert (
            int(flags["CapEff"], 16) == 0
            and flags["NoNewPrivs"].strip() == "1"
            and flags["Seccomp"].strip() == "2"
        )
        assert not output("nsenter", "-n", "-t", pid, "ip", "route", "show", "default")
        mounts = {
            line.split()[4]: set(line.split()[5].split(","))
            for line in (proc / "mountinfo").read_text().splitlines()
        }
        assert "ro" in mounts["/"]
        assert "/data" not in mounts
        assert {"nodev", "nosuid", "noexec", "rw"} <= mounts["/tmp"]
        server_child(row)
        proofs.append(proof)
    a, b = proofs
    assert a["generation"] == b["generation"] == rows[0]["invocation"]
    assert (
        a["bridge"] == b["bridge"]
        and len({a["bridge"], a["net"], b["net"], Path("/proc/1/ns/net").stat().st_ino})
        == 4
    )
    assert a["mnt"] != b["mnt"] and a["pid"] != b["pid"]
    return view


def plain(*args):
    return output(BIN / "skifflet", "compose", "-f", BIN / "compose.yaml", *args)


def api_change(field, value):
    model = json.loads(plain("config", "--format", "json"))
    model["services"]["nginx"][field] = value
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(6)
        sock.connect(str(SOCK))
        with sock.makefile("rb") as stream:

            def exchange(value):
                data = json.dumps(value, separators=(",", ":")).encode()
                assert len(data) <= 2048
                sock.sendall(len(data).to_bytes(4, "big") + data)
                n = int.from_bytes(stream.read(4), "big")
                assert 0 < n <= 65536
                return json.loads(stream.read(n))

            assert exchange({"versions": [[0, 2]]})["version"] == [0, 2]
            return exchange(
                {
                    "version": [0, 2],
                    "operation": {
                        "op": "compose",
                        "action": {"command": "up", "request": "invalid"},
                        "project": model,
                    },
                }
            )


def server_child(row, small=False):
    token = row["invocation"]
    unit = f"skifflet-{token}.service"
    parent = output("systemctl", "show", unit, "-p", "MainPID", "--value")
    children = Path(f"/proc/{parent}/task/{parent}/children").read_text().split()
    assert len(children) == 1
    proc = Path("/proc") / children[0]
    assert (
        proc / "cgroup"
    ).read_text().strip() == f"0::/skifflet.slice/{unit}/workload"
    assert proc.stat().st_uid == 65532
    redis = row["service"] == "redis"
    binary = "redis-server" if redis else "nginx"
    assert (proc / "exe").resolve().name == binary
    expected = b"CACHE_LIMIT=8mb" if redis else b"SITE_NAME=skifflet"
    if small:
        expected = b"CACHE_LIMIT=4mb" if redis else b"SITE_NAME=preview"
    # Nginx may overwrite its argv and environment area with the process
    # title. Check PID 1 and verify Nginx's effective response separately.
    assert expected in (Path("/proc") / parent / "environ").read_bytes().split(b"\0")
    if redis:
        assert expected in (proc / "environ").read_bytes().split(b"\0"), binary
    return int(children[0])


def interrupt(row, pause=False, small=False):
    child = server_child(row, small)
    fd = os.pidfd_open(child)
    try:
        assert server_child(row, small) == child
        if pause:
            signal.pidfd_send_signal(fd, signal.SIGSTOP)
            try:
                until(lambda: compose("ps")["items"][0]["health"] == "unhealthy")
                assert compose("ps")["items"][0]["invocation"] == row["invocation"]
            finally:
                signal.pidfd_send_signal(fd, signal.SIGCONT)
            until(lambda: compose("ps")["items"][0]["health"] == "healthy")
        else:
            signal.pidfd_send_signal(fd, signal.SIGKILL)
    finally:
        os.close(fd)


def page(expected=b"skifflet"):
    conn = http.client.HTTPConnection(*LOCAL, timeout=2)
    try:
        conn.request("GET", "/")
        reply = conn.getresponse()
        assert reply.status == 200 and reply.read(512) == expected
        assert reply.getheader("Server", "").startswith("nginx")
    finally:
        conn.close()


def alternative():
    # Change only admitted inputs in an operator-side file. No guest path
    # travels over the engine API or appears in a workload mount.
    yaml = (
        (BIN / "compose.yaml")
        .read_text()
        .replace('"skifflet"', '"preview"')
        .replace("8mb", "4mb")
        .replace("on-failure:2", "on-failure:1")
    )
    with tempfile.TemporaryDirectory(dir=STATE) as directory:
        source = Path(directory) / "alt.yaml"
        source.write_text(yaml)

        def other(*args, **kwargs):
            return compose("-f", str(source), *args, **kwargs)

        other("up", "--request", "initial", outcome="conflict")
        other("up")
        try:
            compose("up", outcome="conflict")
            compose("down", outcome="conflict")
            rows = other("ps")["items"]
            assert rows[1]["restart_policy"] == "on-failure:1"
            page(b"preview")
            server_child(rows[0], small=True)
            interrupt(rows[1], small=True)
            until(
                lambda: (
                    other("ps")["phase"] == "running"
                    and other("ps")["items"][1]["restarts"] == 1
                )
            )
            page(b"preview")
            interrupt(other("ps")["items"][1], small=True)
            until(lambda: other("ps")["phase"] == "failed")
            private()
        finally:
            other("down")
        print(
            "Alternate YAML served preview with 4mb Redis and exactly one Nginx retry"
        )


def exercise():
    for name in ("redis", "nginx"):
        cli("pull", name)
        assert cli("image", "inspect", name)["platform"] == "linux/amd64"
    for field, value in [
        ("restart", "always"),
        ("environment", {"SITE_NAME": "other"}),
        ("healthcheck", {"test": ["NONE"]}),
    ]:
        assert api_change(field, value)["outcome"] == "rejected"
    assert json.loads(plain("plan", "--local"))["execution_supported"]
    print("Offline imports verified, refused three altered API requests")
    compose("up", "-d", "--request", "initial")
    rows = pair()["items"]
    redis, web = rows
    page()
    logs = compose("logs")["items"]

    def stamp(row, success):
        return next(
            int(line.split()[1])
            for line in row["lines"]
            if line.startswith("skifflet-health ")
            and (not success or line.endswith(" healthy 0"))
        )

    assert stamp(logs[0], True) <= stamp(logs[1], False)
    assert "healthy" in plain("ps")
    assert "healthy 0" in plain("logs", "redis")
    assert "healthy 0" in plain("logs", "nginx")
    compose("up")
    assert pair()["items"] == rows
    print("Both servers healthy, HTTP 200, unchanged up")
    interrupt(redis, pause=True)
    assert pair()["items"] == rows
    print("Redis unhealthy and healthy again without replacement")
    for n in (1, 2):
        interrupt(web)

        def replaced(n=n):
            view = compose("ps")
            assert view["phase"] != "failed", view
            return (
                view["phase"] == "running"
                and len(view["items"]) == 2
                and view["items"][1]["restarts"] == n
            )

        until(replaced)
        a, b = pair()["items"]
        assert a == redis and b["invocation"] != web["invocation"]
        assert b["instance"] != web["instance"]
        web = b
        page()
        print("Nginx recovery", n, "HTTP 200")
    interrupt(web)
    until(lambda: compose("ps")["phase"] == "failed")
    private()
    final = compose("ps")["items"]
    assert final[1]["restarts"] == 2 and final[1]["exit"] != 0
    compose("down")
    print("Third Nginx failure exhausted the budget")
    compose("up")
    redis, web = pair()["items"]
    interrupt(redis)
    until(lambda: compose("ps")["phase"] == "failed")
    until(lambda: not listeners())
    assert compose("ps")["items"][0]["restarts"] == 0
    compose("down")
    print("Redis no-restart policy, publication withdrawn")
    compose("up")
    pair()
    compose("down")
    compose("down")
    assert not compose("ps")["items"]
    alternative()


def main():
    check_guest()
    idle()
    private()
    assert not STATE.exists()
    assert not output("ss", "-H", "-ltn", "sport = :6379")
    before = snapshot()
    start()
    try:
        exercise()
    finally:
        if SOCK.exists():
            try:
                view = compose("ps")
                if view["phase"] != "down":
                    print("Last observation", view)
                    print([r["lines"][-4:] for r in compose("logs")["items"]])
                    compose("down")
            finally:
                stop()
    check_guest()
    idle()
    private()
    assert snapshot() == before
    assert not list(STATE.glob("*/runtime/*"))
    assert not list(Path("/sys/fs/cgroup/skifflet.slice").glob("skifflet-*.service"))
    with db() as conn:
        assert conn.execute("pragma integrity_check").fetchone() == ("ok",)
        rows = conn.execute("select resolved,progress from attempts").fetchall()
        assert len(rows) == 11 and all(r and json.loads(p)["clean"] for r, p in rows)
        assert conn.execute(
            "select phase,retries from compose_runs order by rowid"
        ).fetchall() == [("down", 2), ("down", 0), ("down", 0), ("down", 1)]
        print("Four generations, eleven clean jobs, no network drift")


if __name__ == "__main__":
    main()
