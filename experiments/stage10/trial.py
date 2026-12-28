"""Disposable guest trial. Keep all raw files private."""

import csv
import fcntl
import io
import json
import os
import re
import signal
import subprocess
import time
from pathlib import Path

BASE = Path("/var/lib/skifflet-stage10")
RESULT = Path("/var/lib/skifflet-stage10-trial")
ROOT = Path("/opt/skifflet-stage10")
BIN = ROOT / "skifflet"
UNIT = "skifflet-stage10.service"
SOCK = Path("/run/skifflet-stage10/control")
MODES = ("off", "online", "disconnected", "stalled")


def check(ok, why):
    if not ok:
        raise RuntimeError(why)


def command(*args):
    return subprocess.check_output(args, text=True, timeout=12).strip()


def cli(*args):
    return json.loads(command(BIN, *args, "--json"))


def soon(fn):
    end = time.monotonic() + 10
    while not fn():
        check(time.monotonic() < end, fn)
        time.sleep(0.04)


def start():
    command(
        "systemd-run",
        "--quiet",
        "--collect",
        "--unit",
        UNIT,
        "-p",
        "RuntimeDirectory=skifflet-stage10",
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
    soon(SOCK.is_socket)
    cli("ps")


def end():
    command("systemctl", "stop", UNIT)
    soon(lambda: not SOCK.exists())


def launch(workload, key):
    return cli("run", workload, "--revision", "v1", "--request", key)["invocation"]


def finish(i, stop=False):
    if stop:
        cli("stop", i, "--request", "stop-" + i)
    answer = cli("wait", i)
    check(answer["outcome"] == "complete", answer)
    cli("rm", i, "--request", "rm-" + i)
    soon(lambda: cli("inspect", i)["clean"])
    return answer


class Channel:
    """Hold an independent writer open only for the reader's lifetime."""

    def __init__(self, mode, suffix):
        self.child = None
        self.r = self.w = None
        self.out = BASE / (suffix + ".jsonl")
        if mode == "off":
            return
        path = BASE / "outbox"
        if not path.exists():
            os.mkfifo(path, 0o600)
        self.r = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        self.w = os.open(path, os.O_WRONLY | os.O_NONBLOCK)
        check(fcntl.fcntl(self.w, fcntl.F_SETPIPE_SZ, 4096) == 4096, "pipe budget")
        if mode == "stalled":
            return
        os.set_blocking(self.r, True)
        with self.out.open("xb") as f:
            self.child = subprocess.Popen(
                [BIN, "catalog", "read"], stdin=self.r, stdout=f
            )
        os.close(self.r)
        self.r = None

    def close(self):
        for fd in (self.r, self.w):
            if fd is not None:
                os.close(fd)
        self.r = self.w = None
        if self.child:
            check(self.child.wait(10) == 0, "reader")
            self.child = None

    def consumed(self, count):
        soon(lambda: len(self.out.read_bytes().splitlines()) == count)


def identity(i):
    path = BASE / i
    child = dict(x.split("=", 1) for x in (path / "created").read_text().splitlines())
    pid = child["pid"]
    status = Path("/proc", pid, "stat").read_text().split(") ")[1].split()
    check(status[1] == "1" and status[19] == child["start"], "process match")
    return [i, cli("inspect", i)["instance"], child["manager"], pid, child["start"]]


def run(mode):
    BASE.mkdir(mode=0o700)
    start()
    channel = Channel(mode, "stream")
    trace = []
    ids = []

    def step():
        state = [cli("inspect", i) for i in ids]
        status = "off"
        if mode != "off":
            status = cli("catalog", "publish")["delivery"]
        trace.append({"state": state, "delivery": status})
        if mode == "online" or (mode == "disconnected" and len(trace) <= 4):
            check(status == "accepted", "reader refused")
            channel.consumed(len(trace))
        if mode == "disconnected" and len(trace) == 4:
            channel.close()

    def add(workload, key):
        i = launch(workload, key)
        ids.append(i)
        if workload.startswith("checkout"):
            soon(lambda: cli("inspect", i)["phase"] == "running")
        else:
            finish(i)
        step()
        return i

    add("setup-failure", "fail")
    add("job-error", "job")
    a = add("checkout-a", "first")
    b = add("checkout-b", "peer")
    original = [identity(a), identity(b)]
    command("systemctl", "kill", "--kill-whom=main", "--signal=KILL", UNIT)
    soon(lambda: not SOCK.exists())
    start()
    check([identity(a), identity(b)] == original, "controller adoption")
    step()
    finish(a, True)
    step()
    replacement = add("checkout-a", "second")
    check(
        identity(b) == original[1] and identity(replacement)[1] != original[0][1],
        "replacement",
    )
    if mode == "online":
        queries = [
            ("services",),
            ("instances", "checkout"),
            ("dependencies", "consumer"),
            ("consumers", "checkout"),
            ("impact", "drain", "local"),
        ]
        answers = [cli(*args) for args in queries]
        (BASE / "queries").write_text(json.dumps(answers))
        check(identity(b) == original[1], "read caused a change")
    finish(b, True)
    step()
    finish(replacement, True)
    step()
    channel.close()
    if mode in ("disconnected", "stalled"):
        fresh = Channel("online", "fresh")
        check(cli("catalog", "publish")["delivery"] == "accepted", "recovery")
        fresh.consumed(1)
        fresh.close()
    check(cli("ps")["items"] == [], "unresolved job")
    end()
    soon(lambda: all((BASE / i / "timeout").is_file() for i in ids[1:]))
    (BASE / "trace").write_text(json.dumps(trace))
    (BASE / "outbox").unlink(missing_ok=True)
    BASE.rename(RESULT / mode)
    print(mode, [row["delivery"] for row in trace], flush=True)


def compare():
    # Supply only case names and proposed drains to the unmodified CLI.
    expected = (ROOT / "impact.csv").read_text()
    output = io.StringIO()
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(expected.splitlines()[0].split(","))
    for case, drain in dict.fromkeys(
        (r["case"], r["drain"]) for r in csv.DictReader(io.StringIO(expected))
    ):
        result = cli("impact", "drain", drain, "--scenario", case)
        check(
            result["source"] == "synthetic"
            and result["case"] == case
            and result["drain"] == [drain],
            "source",
        )
        (RESULT / (case + ".json")).write_text(json.dumps(result))
        for a in result["answers"]:

            def labels(side):
                deps = side["dependencies"]
                if not deps:
                    return side["state"]
                parts = [
                    c["identity"]["host"] + ("?" if c["state"] == "unknown" else "")
                    for c in deps[0]["candidates"]
                    if c["state"] != "excluded"
                ]
                return ", ".join(parts) or ("?" if deps[0]["gaps"] else "none")

            c = a["before"]["caller"]
            writer.writerow(
                [
                    case,
                    drain,
                    c["host"],
                    c["service"] + "." + a["before"]["operation"],
                    labels(a["before"]),
                    labels(a["after"]),
                    a["impact"],
                ]
            )
    check(
        output.getvalue() == expected and len(expected.splitlines()) == 93,
        "replay changed",
    )
    (RESULT / "impact.csv").write_text(output.getvalue())
    print("All 92 synthetic assessments match", flush=True)


def main():
    check(
        os.geteuid() == 0
        and not BASE.exists()
        and not RESULT.exists()
        and not SOCK.exists(),
        "fresh trial required",
    )
    check(
        os.uname().machine == "x86_64"
        and command("systemd-detect-virt", "--vm") != "none",
        "guest",
    )
    check(
        Path("/proc/1/comm").read_text().strip() == "systemd"
        and command("stat", "-fc", "%T", "/sys/fs/cgroup") == "cgroup2fs",
        "system manager",
    )
    check(
        {"memory", "cpu", "pids"}
        <= set(Path("/sys/fs/cgroup/cgroup.controllers").read_text().split()),
        "controllers",
    )
    check(len(Path("/proc/swaps").read_text().splitlines()) == 1, "swap")
    os.umask(0o077)
    RESULT.mkdir(mode=0o700)

    def timeout(*_):
        raise TimeoutError("driver budget")

    signal.signal(signal.SIGALRM, timeout)
    signal.alarm(260)
    try:
        for mode in MODES:
            run(mode)
        BASE.mkdir(mode=0o700)
        compare()
    except BaseException:
        signal.alarm(0)
        subprocess.run(["systemctl", "stop", UNIT], timeout=12, check=False)
        if BASE.exists():
            for d in BASE.iterdir():
                if (
                    re.fullmatch("[0-9a-f]{32}", d.name)
                    and (d / "intent").is_file()
                    and not (d / "result").exists()
                ):
                    subprocess.run(
                        ["systemctl", "stop", f"skifflet-{d.name}.service"],
                        timeout=12,
                        check=False,
                    )
        raise
    finally:
        signal.alarm(0)


if __name__ == "__main__":
    main()
