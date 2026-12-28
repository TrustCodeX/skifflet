"""Stage 9 black-box driver for an approved disposable guest. No user payloads."""

import concurrent.futures
import json
import os
import re
import signal
import socket
import sqlite3
import struct
import subprocess
import sys
import time
from pathlib import Path

BASE = Path("/var/lib/skifflet-stage9")
BIN = "/opt/skifflet-stage9/skifflet"
SOCK = "/run/skifflet-stage9/control"
UNIT = "skifflet-stage9.service"
DB = BASE / "ledger.db"
BOOT = Path("/proc/sys/kernel/random/boot_id").read_text().strip()


def check(ok, detail):
    if not ok:
        raise RuntimeError(detail)


def command(*args):
    return subprocess.check_output(args, text=True, timeout=12).strip()


def soon(test, seconds=9):
    deadline = time.monotonic() + seconds
    while True:
        value = test()
        if value:
            return value
        check(time.monotonic() < deadline, test)
        time.sleep(0.04)


def cli(*args, error=None):
    p = subprocess.run(
        [BIN, *args, "--json"], check=False, capture_output=True, text=True, timeout=9
    )
    check(p.returncode == (1 if error else 0), (args, p.stdout, p.stderr))
    data = json.loads(p.stdout)
    check(data["version"] == 1 and (not error or data["outcome"] == error), data)
    return data


def save(name, obj):
    with (BASE / name).open("x") as f:
        json.dump(obj, f, sort_keys=True)
        f.flush()
        os.fsync(f.fileno())


def row(name, **observed):
    print(name, flush=True)
    save("test-" + name, observed)


def start():
    command(
        "systemd-run",
        "--collect",
        "--quiet",
        "--unit",
        UNIT,
        "-p",
        "RuntimeDirectory=skifflet-stage9",
        "-p",
        "RuntimeDirectoryMode=0700",
        "-p",
        "LimitCORE=0",
        "-p",
        "MemoryMax=192M",
        "-p",
        "TasksMax=48",
        BIN,
        "controller",
    )
    soon(lambda: Path(SOCK).is_socket())
    cli("ps")


def main_pid():
    return int(command("systemctl", "show", UNIT, "-p", "MainPID", "--value"))


def crash(paused=False):
    pid = main_pid()
    check(pid > 1, "controller unavailable")
    if paused:
        soon(
            lambda: (
                Path(f"/proc/{pid}/stat").read_text().split(") ")[1].startswith("T ")
            )
        )
    command("systemctl", "kill", "--signal=KILL", "--kill-whom=main", UNIT)
    soon(lambda: not Path(SOCK).exists() and not main_pid())


def run(name, key, **opts):
    return cli("run", name, "--revision", "v1", "--request", key, **opts)


def wait_phase(i, phase):
    def match():
        r = cli("inspect", i)
        return r if r["phase"] == phase else None

    return soon(match)


def remove(i):
    receipt = cli("rm", i, "--request", "rm-" + i)
    soon(lambda: cli("inspect", i)["clean"])
    check(receipt == cli("rm", i, "--request", "rm-" + i), "rm retry")
    check(not list((BASE / i / "runtime").iterdir()), "runtime left")


def finish(i, stop=False, code=0):
    if stop:
        cli("stop", i, "--request", "stop-" + i)
    r = cli("wait", i)
    check(r["outcome"] == "complete" and r["result"]["code"] == code, r)
    remove(i)
    return r


def fields(path):
    return dict(line.split("=", 1) for line in path.read_text().splitlines())


def protocol():
    denied = subprocess.run(
        ["setpriv", "--reuid=65534", "--regid=65534", "--clear-groups", BIN, "ps"],
        check=False,
        capture_output=True,
        timeout=5,
    )
    check(denied.returncode and b"Permission denied" in denied.stderr, denied.stderr)
    cases = [
        b'{"version":1,"version":1,"args":["ps"]}',
        b'{"version":2,"args":["ps"]}',
        b'{"version":1,"args":["ps"],"extra":1}',
        b'{"',
        b"",
    ]
    for msg in cases:
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(3)
            s.connect(SOCK)
            s.sendall(struct.pack(">I", len(msg) or 2049) + msg)
            (n,) = struct.unpack(">I", s.recv(4, socket.MSG_WAITALL))
            check(
                json.loads(s.recv(n, socket.MSG_WAITALL))["outcome"] == "rejected", msg
            )
    run("not-a-profile", "req", error="rejected")
    check(not cli("ps")["items"], "protocol side effects")
    row("protocol", malformed=len(cases), denied=True)


def pressure():
    a = run("checkout-a", "neighbor")["invocation"]
    wait_phase(a, "running")
    for name in (
        "missing-leaf",
        "missing-controller",
        "setup-failure",
        "denied",
        "limit-cpu",
        "limit-memory",
        "limit-pids",
    ):
        i = run(name, "limits")["invocation"]
        d = BASE / i
        if name in ("denied", "limit-cpu", "limit-pids"):
            marker = {
                "denied": "denied",
                "limit-cpu": "cpu",
                "limit-pids": "pids-full",
            }[name]
            soon(
                lambda marker=marker, i=i: (
                    "stage4 out " + marker in cli("logs", i)["lines"]
                )
            )
            if name == "limit-pids":
                check(
                    Path(
                        f"/sys/fs/cgroup/skifflet.slice/skifflet-{i}.service/workload/pids.current"
                    )
                    .read_text()
                    .strip()
                    == "32",
                    "pids",
                )
            cli("stop", i, "--request", "end")
        r = cli("wait", i)
        check(r["outcome"] == "complete", r)
        if name in ("missing-controller", "missing-leaf", "setup-failure"):
            check(not r["instance"] and r["result"]["source"] == "launcher", r)
            check(
                r["result"]["status"] == ("KILL" if name == "setup-failure" else "78"),
                r,
            )
        else:
            need = "KILL" if name in ("limit-pids", "limit-memory") else "0"
            check(r["result"]["status"] == need, r)
            counters = json.loads(
                soon(
                    lambda d=d: (
                        (d / "counters").exists() and (d / "counters").read_text()
                    )
                )
            )
            for label, (key, field) in {
                "limit-memory": ("memory.events.local", "oom_kill"),
                "limit-pids": ("pids.events", "max"),
                "limit-cpu": ("cpu.stat", "nr_throttled"),
            }.items():
                if label == name:
                    check(
                        int(dict(x.split() for x in counters[key].splitlines())[field])
                        > 0,
                        name,
                    )
        remove(i)
        wait_phase(a, "running")
        row(name, invocation=i, neighbor=a)
    finish(a, True)


def retries():
    for marker in ("commit", "reply"):
        (BASE / ("pause-" + marker)).touch()
        p = subprocess.Popen(
            [BIN, "run", "job-error", "--revision", "v1", "--request", marker],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        crash(True)
        check(p.wait(8) != 0, "lost reply")
        with sqlite3.connect(DB) as db:
            ids = db.execute(
                "select id from receipts where key=?", (marker,)
            ).fetchall()
        check(len(ids) == int(marker == "reply"), ids)
        start()
        receipt = run("job-error", marker)
        i = receipt["invocation"]
        check(not ids or ids == [(i,)], "second invocation")
        finish(i, code=42)
        check(receipt == run("job-error", marker), "retry")
        row("lost-" + marker, invocation=i, committed=len(ids))
    (BASE / "pause-import").touch()
    i = run("job-error", "import")["invocation"]
    crash(True)
    start()
    check(cli("wait", i)["result"]["code"] == 42, "lost exit")
    (BASE / "pause-cleanup").touch()
    cli("rm", i, "--request", "interrupt")
    crash(True)
    start()
    soon(lambda: cli("inspect", i)["clean"])
    check(cli("wait", i)["result"]["code"] == 42, "cleanup changed result")
    row("interrupt", invocation=i)


def storage():
    (BASE / "quota").touch()
    run("job-zero", "quota", error="unavailable")
    (BASE / "quota").unlink()
    check(
        "SQLITE_FULL"
        in command("journalctl", "-b", "-u", UNIT, "--quiet", "-o", "cat"),
        "quota",
    )
    with sqlite3.connect(DB) as db:
        db.execute("begin exclusive")
        run("job-zero", "locked", error="unavailable")
        check(
            not db.execute(
                "select id from receipts where key in ('locked','quota')"
            ).fetchall(),
            "unexpected write",
        )
    i = run("job-zero", "locked")["invocation"]
    finish(i)
    row("storage", invocation=i, denied=2)


def startup():
    for case in ("cancel", "expiry"):
        (BASE / "hold-next").touch()
        i = run("checkout-c", case)["invocation"]
        d = BASE / i
        soon(lambda d=d: (d / "handoff").exists())
        if case == "cancel":
            cli("stop", i, "--request", "cancel-stop")
            soon(lambda d=d: (d / "refused").exists())
        else:
            crash()
            soon(lambda d=d: (d / "result").exists())
            start()
        r = finish(i, code=None)
        check(
            r["result"]["source"] == "init"
            and fields(d / "decision")["winner"] == "cancel"
            and not (d / "start").exists(),
            r,
        )
        row(case, invocation=i)


def continuous(i):
    manager = fields(BASE / i / "launcher")["manager"]
    text = command(
        "journalctl",
        "--quiet",
        "-o",
        "cat",
        "_SYSTEMD_INVOCATION_ID=" + manager,
        "_SYSTEMD_UNIT=skifflet-" + i + ".service",
    )
    counts = []
    for stream in ("out", "err"):
        values = [
            s.split(" ", 2)[2]
            for s in text.splitlines()
            if s.startswith("stage2 " + stream + " ")
        ]
        check(values and values[-1] == f"end {len(values) - 1}", (stream, values[-3:]))
        check(values[:-1] == list(map(str, range(1, len(values)))), "numbering gap")
        counts.append(len(values) - 1)
    check(counts[0] == counts[1] and counts[0] > 0, counts)
    save(i + "/sequence", {"lines": text.splitlines()})
    return counts[0]


def identity(i):
    d = BASE / i
    child = fields(d / "created")
    pid = child["pid"]
    proc = Path("/proc") / pid
    check(
        (proc / "stat").read_text().split(") ")[1].split()[19] == child["start"],
        "PID reuse",
    )
    check(
        (proc / "cgroup").read_text().strip()
        == f"0::/skifflet.slice/skifflet-{i}.service/workload",
        "membership",
    )
    status = dict(x.split(":", 1) for x in (proc / "status").read_text().splitlines())
    check(
        status["PPid"].strip() == "1" and status["NSpid"].split() == [pid, "1"],
        "parent",
    )
    for name in ("Uid", "Gid"):
        check(status[name].split() == ["65532"] * 4, name)
    check(
        status["NoNewPrivs"].strip() == "1" and status["Seccomp"].strip() == "2",
        "isolation",
    )
    for k in ("CapInh", "CapPrm", "CapEff", "CapBnd", "CapAmb"):
        check(int(status[k], 16) == 0, k)
    for k in ("pid", "net", "mnt", "uts", "ipc", "cgroup"):
        check(not (proc / "ns" / k).samefile("/proc/1/ns/" + k), k)
    mounts = {
        line.split()[4]: line.split()[5].split(",")
        for line in (proc / "mountinfo").read_text().splitlines()
    }
    check(
        set(mounts) == {"/", "/proc", "/tmp", "/dev"} and "ro" in mounts["/"], "mounts"
    )
    check(
        not Path("/proc", fields(d / "launcher")["pid"]).exists(), "resident launcher"
    )
    return [child["manager"], pid, child["start"], wait_phase(i, "running")["instance"]]


def recovery(stalled):
    tag = "stalled" if stalled else "disabled"
    with concurrent.futures.ThreadPoolExecutor(3) as pool:
        race = [pool.submit(run, "checkout-a", tag) for _ in range(2)]
        other = pool.submit(run, "checkout-b", tag)
        r = race[0].result()
        check(r == race[1].result(), "duplicate receipt")
        a, b = r["invocation"], other.result()["invocation"]
    cli("run", "checkout-a", "--revision", "v2", "--request", tag, error="conflict")
    run("checkout-a", tag + "-busy", error="conflict")
    wait_phase(a, "running")
    wait_phase(b, "running")
    check({x["invocation"] for x in cli("ps")["items"]} == {a, b}, "ps")
    first = [identity(a), identity(b)]
    reader = socket.socket(socket.AF_UNIX)
    if stalled:
        # Send one complete snapshot request and never consume its reply.
        reader.connect(SOCK)
        msg = b'{"version":1,"args":["ps"]}'
        reader.sendall(struct.pack(">I", len(msg)) + msg)
    waiter = subprocess.Popen(
        [BIN, "wait", a], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )
    time.sleep(0.2)
    check(waiter.poll() is None, "early return")
    waiter.terminate()
    waiter.wait(3)
    crash()
    time.sleep(0.5)
    start()
    reader.close()
    check([identity(a), identity(b)] == first, "adoption")
    check(cli("logs", a)["coverage"] == "partial", "bounded logs")
    finish(a, True)
    new = run("checkout-a", tag + "-new")["invocation"]
    wait_phase(new, "running")
    check(new != a and identity(new)[-1] != first[0][-1], "replacement")
    check(run("checkout-a", tag) == r, "old receipt")
    cli("stop", a, "--request", "stop-" + a)
    cli("stop", a, "--request", "late-" + tag)
    check(identity(b) == first[1], "neighbor changed")
    wait_phase(new, "running")
    finish(new, True)
    finish(b, True)
    counts = [continuous(i) for i in (a, b, new)]
    row(tag, ids=[a, b, new], before=first, counts=counts)


def evidence():
    # Offline publication cannot depend on controller availability or a write lock.
    i = run("checkout-c", "locked-exit")["invocation"]
    wait_phase(i, "running")
    with sqlite3.connect(DB) as db:
        db.execute("begin exclusive")
        command("systemctl", "stop", f"skifflet-{i}.service")
        soon(lambda: (BASE / i / "result").exists())
        db.rollback()
    finish(i)
    row("locked-exit", invocation=i)

    # Leave the original evidence intact in a separate private file.
    i = run("job-zero", "conflict")["invocation"]
    check(cli("wait", i)["result"]["code"] == 0, "exit")
    d = BASE / i
    (d / "result").rename(d / "saved-result")
    (d / "result").write_text(
        (d / "saved-result").read_text().replace("status=0", "status=42")
    )
    cli("rm", i, "--request", "conflict-clean")
    r = wait_phase(i, "quarantine")
    check(r["result"]["code"] == 0 and not r["clean"], r)
    run("job-zero", "blocked", error="conflict")
    (d / "result").rename(d / "conflict")
    (d / "saved-result").rename(d / "result")
    row("conflict", invocation=i)


def before():
    check(not DB.exists(), "fresh directory required")
    save("boot", BOOT)
    start()
    protocol()
    retries()
    storage()
    startup()
    pressure()
    recovery(False)
    recovery(True)
    evidence()
    # Leave a completed attempt with deliberately withheld evidence and a
    # running replica for an independently authorized guest reboot.
    lost = run("checkout-c", "missing")["invocation"]
    wait_phase(lost, "running")
    live = run("checkout-b", "reboot")["invocation"]
    wait_phase(live, "running")
    crash()
    command("systemctl", "stop", f"skifflet-{lost}.service")
    (BASE / lost / "result").rename(BASE / lost / "held")
    check(not (BASE / live / "result").exists(), "premature stop")
    save("pending", [lost, live])
    print("Ready for a separate guest reboot", flush=True)


def after():
    check(json.loads((BASE / "boot").read_text()) != BOOT, "new boot required")
    lost, live = json.loads((BASE / "pending").read_text())
    start()
    r = cli("wait", lost, error="unknown")
    check(r["phase"] == "interrupted" and r["result"] is None, r)
    run("checkout-c", "unsafe", error="conflict")
    (BASE / lost / "held").rename(BASE / lost / "result")
    finish(lost)
    r = finish(live)
    check(r["instance"] and r["result"]["source"] == "main", r)
    check(
        cli("wait", run("job-error", "reply")["invocation"])["result"]["code"] == 42,
        "history",
    )
    check(
        [r["phase"] for r in cli("ps")["items"]] == ["quarantine"],
        "unexpected active workload",
    )
    command("systemctl", "stop", UNIT)
    row("reboot", ids=[lost, live], boot=BOOT, interrupted=True)


def emergency():
    command("systemctl", "stop", UNIT)
    for d in BASE.iterdir():
        if (
            re.fullmatch("[0-9a-f]{32}", d.name)
            and (d / "intent").is_file()
            and not (d / "result").exists()
        ):
            subprocess.run(
                ["systemctl", "stop", "skifflet-" + d.name + ".service"],
                check=False,
                timeout=8,
            )


def main():
    check(sys.argv[1:] in (["before"], ["after"]), "choose before or after")
    check(
        os.geteuid() == 0
        and BASE.stat().st_uid == 0
        and BASE.stat().st_mode & 0o077 == 0,
        "private guest",
    )
    check(
        command("systemd-detect-virt", "--vm") != "none"
        and Path("/proc/1/comm").read_text().strip() == "systemd",
        "guest",
    )
    check(
        len(Path("/proc/swaps").read_text().splitlines()) == 1,
        "disable swap in the guest profile",
    )
    check(
        os.uname().machine == "x86_64"
        and Path("/etc/debian_version").read_text().startswith("13."),
        "host",
    )
    check(command("stat", "-fc", "%T", "/sys/fs/cgroup") == "cgroup2fs", "cgroups")
    check(command("systemctl", "is-active", "systemd-journald") == "active", "journal")

    def expired(*_):
        raise TimeoutError("external safety budget")

    signal.signal(signal.SIGALRM, expired)
    signal.alarm(180)
    try:
        (before if sys.argv[1] == "before" else after)()
    except BaseException:
        signal.alarm(0)
        emergency()
        raise
    finally:
        signal.alarm(0)


if __name__ == "__main__":
    main()
