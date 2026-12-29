"""ADR 0046 tag and terminal checks. Only run in a fresh, disposable amd64 guest."""

import errno
import hashlib
import json
import os
import pty
import select
import signal
import sqlite3
import subprocess
import sys
import termios
import time
from pathlib import Path

BIN = Path("/opt/skifflet-v080")
STATE = Path("/var/lib/skifflet-v080")
UNIT = "skifflet-v080.service"
SOCK = Path("/run/skifflet-v080/api.sock")


def cli(*args, outcome="ok"):
    proc = subprocess.run(
        [BIN / "skifflet", *args, "--json"],
        check=False,
        capture_output=True,
        text=True,
        timeout=105,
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


def start(online=False):
    props = [
        "Type=exec",
        "RuntimeDirectory=skifflet-v080",
        "RuntimeDirectoryMode=0700",
        "StateDirectory=skifflet-v080",
        "StateDirectoryMode=0700",
        "UMask=0077",
        "LimitCORE=0",
        "MemoryMax=192M",
        "TasksMax=48",
        "Restart=no",
        "BindReadOnlyPaths=/opt/skifflet-v080/hosts:/etc/hosts"
        if online
        else "IPAddressDeny=any",
    ]
    subprocess.run(
        [
            "systemd-run",
            "--quiet",
            "--collect",
            "--unit",
            UNIT,
            *([] if online else ["--setenv=SKIFFLET_OFFLINE=1"]),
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


def output(*args):
    return subprocess.check_output(args, text=True, timeout=5).strip()


def snapshot():
    return (
        output("ip", "-o", "link"),
        output("ip", "route"),
        output("ip", "-6", "route"),
        hashlib.sha256(output("nft", "-s", "list", "ruleset").encode()).hexdigest(),
        sorted(output("lsns", "-n", "-t", "net", "-o", "NS").split()),
    )


def idle():
    for proc in Path("/proc").glob("[0-9]*"):
        try:
            assert proc.stat().st_uid not in (65530, 65531, 65532)
        except FileNotFoundError:
            pass


def run(image, key, *args, outcome="accepted"):
    return cli("run", image, "--request", key, *args, outcome=outcome)


def live(receipt):
    token = receipt["invocation"]
    until(
        lambda: any(
            x["invocation"] == token and x["phase"] == "running"
            for x in cli("ps")["items"]
        )
    )
    info = cli("inspect", token)
    pid = output(
        "systemctl",
        "show",
        "skifflet-" + token + ".service",
        "-p",
        "MainPID",
        "--value",
    )
    proc = Path("/proc") / pid
    status = dict(
        line.split(":", 1) for line in (proc / "status").read_text().splitlines()
    )
    assert status["Uid"].split() == ["65532"] * 4 and int(status["CapEff"], 16) == 0
    assert status["NoNewPrivs"].strip() == "1" and status["Seccomp"].strip() == "2"
    assert os.readlink(proc / "ns/net") != os.readlink("/proc/1/ns/net")
    assert {
        line.split(":")[0].strip()
        for line in (proc / "net/dev").read_text().splitlines()[2:]
    } <= {"lo"}
    assert info["phase"] == "running"
    mounts = (proc / "mountinfo").read_text().splitlines()
    (root,) = [line.split()[5] for line in mounts if line.split()[4] == "/"]
    assert "ro" in root.split(",")
    return (proc / "ns/net").stat().st_ino


ALPINE = "alpine:latest"
BUSY = "busybox:1.37.0-musl"


def pulls():
    assert not STATE.exists()
    start(True)
    try:
        assert not cli("images")["items"]
        for ref in ("example.invalid/test:latest", "busybox:unknown", "user/repo:tag"):
            cli("pull", ref, outcome="rejected")
        for ref in [ALPINE, BUSY]:
            for warm in [False, True]:
                result = cli("pull", ref)
                assert result["cached"] == warm and result["tag"] == ref
                view = cli("image", "inspect", "docker.io/library/" + ref)
                assert view["digest"] == result["digest"] and view["tag"] == ref
                print(ref, "warm" if warm else "cold", view["digest"])
    finally:
        stop()


def foreground(image, *cmd, code=0, expected=""):
    r = subprocess.run(
        [BIN / "skifflet", "run", image, *cmd],
        check=False,
        capture_output=True,
        text=True,
        timeout=40,
    )
    assert r.returncode == code and r.stdout.strip() == expected and not r.stderr, (
        cmd,
        r,
    )


def shell(scenario):
    pid, fd = pty.fork()
    if not pid:
        os.execv(BIN / "skifflet", ["skifflet", "run", "-it", "alpine", "sh"])
    status = None

    def read(marker):
        data = b""
        end = time.monotonic() + 12
        while marker not in data and time.monotonic() < end:
            if select.select([fd], [], [], 0.25)[0]:
                try:
                    chunk = os.read(fd, 4096)
                except OSError as error:
                    if error.errno != errno.EIO:
                        raise
                    break
                if not chunk:
                    break
                data += chunk
                assert len(data) < 65536 and b"\x1b" not in data
        assert marker in data, (marker, data)
        return data

    try:
        termios.tcsetwinsize(fd, (24, 80))
        saved = termios.tcgetattr(fd)
        prompt = b"skifflet:/$ "
        read(prompt)
        (receipt,) = cli("ps")["items"]
        token = receipt["invocation"]
        live(receipt)
        unit = "skifflet-" + token + ".service"
        assert (
            output("systemctl", "show", unit, "-p", "RuntimeMaxUSec", "--value")
            == "10min"
        )
        proc = Path("/proc") / output(
            "systemctl", "show", unit, "-p", "MainPID", "--value"
        )
        slave = proc / "root/dev/pts/0"
        assert all(os.path.samefile(slave, proc / "fd" / str(i)) for i in range(3))
        assert any(
            " /dev/pts " in line and " - devpts " in line
            for line in (proc / "mountinfo").read_text().splitlines()
        )
        assert json.loads((STATE / token / "verified-limits").read_bytes()) == {
            "cpu.max": "50000 100000",
            "memory.max": "67108864",
            "pids.max": "32",
        }
        if scenario == "exit":
            termios.tcsetwinsize(fd, (31, 99))
            read(prompt)
            os.write(fd, b"id -u; tty; stty size; printf '\\033]52;test\\007\\n'\r")
            data = read(prompt)
            assert (
                b"\r\n65532\r\n" in data
                and b"31 99" in data
                and b"\r\n]52;test" not in data
                and b"/dev/" in data
            ), data
            os.write(fd, b"sleep 30\r")
            time.sleep(0.4)
            os.write(fd, b"\x03")
            read(prompt)
            os.write(fd, b"echo $?\r")
            assert b"130" in read(prompt)
            os.write(fd, b"exit 42\r")
        elif scenario == "input":
            os.write(fd, b"stty raw -echo; echo READY; cat >/dev/null\r")
            read(b"\r\nREADY\n")
            os.set_blocking(fd, False)
            remaining = 256 * 1024
            until_time = time.monotonic() + 10
            while remaining:
                assert time.monotonic() < until_time
                if select.select([], [fd], [], 0.25)[1]:
                    remaining -= os.write(fd, b"a" * min(4096, remaining))
            read(b"terminal input limit")
        elif scenario == "output":
            os.write(fd, b"yes x\r")
            tail = b""
            total = 0
            deadline = time.monotonic() + 15
            while b"terminal output limit" not in tail:
                assert time.monotonic() < deadline and total < 1050000
                if select.select([fd], [], [], 0.2)[0]:
                    chunk = os.read(fd, 8192)
                    total += len(chunk)
                    tail = tail[-80:] + chunk
            assert 1000000 < total < 1050000
        elif scenario == "logout":
            os.write(fd, b"\x04")
        elif scenario == "abort":
            os.write(fd, b"\x1d")
        else:
            os.kill(pid, signal.SIGKILL)

        def done():
            nonlocal status
            finished, result = os.waitpid(pid, os.WNOHANG)
            if finished:
                status = result
            return finished

        until(done)
        actual = os.waitstatus_to_exitcode(status)
        assert (
            actual
            == {
                "exit": 42,
                "logout": 0,
                "abort": 1,
                "lost": -9,
                "input": 1,
                "output": 1,
            }[scenario]
        ), (
            scenario,
            actual,
        )
        if scenario != "lost":
            assert termios.tcgetattr(fd) == saved
        until(lambda: not cli("ps")["items"])
        assert cli("inspect", token, outcome="complete")["clean"]
        assert not list(SOCK.parent.glob("pty-*"))
        print("terminal", scenario, "verified")
    finally:
        os.close(fd)
        if status is None:
            os.kill(pid, signal.SIGKILL)
            os.waitpid(pid, 0)


def exercise():
    assert len(cli("images")["items"]) == 2
    for ref in [ALPINE, BUSY]:
        before = cli("image", "inspect", ref)
        cli("pull", ref, outcome="unavailable")
        assert cli("image", "inspect", ref) == before
        run(ref, "shell", "--", "sh", outcome="rejected")
        run(ref, "split", "--", "echo", "Hello", "Skifflet", outcome="rejected")
    print("Offline refresh failed closed and preserved both bindings")
    foreground(ALPINE, "echo", "Hello Skifflet", expected="Hello Skifflet")
    foreground(BUSY, "id", "-u", expected="65532")
    foreground("alpine", "false", code=1)
    print("Foreground argv, UID and nonzero exit verified")
    for scenario in ["exit", "logout", "abort", "lost", "input", "output"]:
        shell(scenario)
    for ref in [ALPINE, BUSY]:
        cli("rmi", ref)


def main():
    check_guest()
    idle()
    before = snapshot()
    if sys.argv[1:] == ["pull"]:
        pulls()
    elif sys.argv[1:] == ["run"]:
        session = start()
        try:
            assert "terminal" in session["capabilities"]
            exercise()
        finally:
            try:
                for item in cli("ps")["items"]:
                    token = item["invocation"]
                    cli(
                        "stop",
                        token,
                        "--request",
                        "stopfail-" + token,
                        outcome="accepted",
                    )
                    cli("wait", token, outcome="complete")
                    cli(
                        "rm", token, "--request", "cleanup-" + token, outcome="accepted"
                    )
                    until(
                        lambda token=token: cli("inspect", token, outcome="complete")[
                            "clean"
                        ]
                    )
            finally:
                stop()
        assert not list((STATE / "images").iterdir())
        assert not list(STATE.glob("*/runtime/*"))
        assert not list(
            Path("/sys/fs/cgroup/skifflet.slice").glob("skifflet-*.service")
        )
        with sqlite3.connect(f"file:{STATE}/ledger.db?mode=ro", uri=True) as conn:
            assert conn.execute("pragma integrity_check").fetchone() == ("ok",)
            rows = conn.execute("select resolved,progress from attempts").fetchall()
            assert len(rows) == 9 and all(r and json.loads(p)["clean"] for r, p in rows)
            print("Nine attempts resolved and clean")
    else:
        raise SystemExit("Specify pull or run")
    check_guest()
    idle()
    assert snapshot() == before
    print("No network drift")


if __name__ == "__main__":
    main()
