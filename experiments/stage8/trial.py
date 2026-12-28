"""Privileged Stage 8 harness. Only for the approved, disposable Linux guest."""

import argparse
import concurrent.futures
import fcntl
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import threading
import time
import uuid

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import stage1 as s
from stage1 import BOOT, check, command, digest, fields, save
from audit import CASES, verify, write_csv

BASE = s.BASE = Path("/var/lib/skifflet-stage8")
BIN = s.BIN = HERE / "skifflet-stage8"
s.PAYLOAD = HERE / "fixture"
s.TEMPLATE = HERE / "config.template.json"
INPUTS = ("audit.py", "config.template.json", "fixture", "skifflet-stage8", "stage1.py", "trial.py")
START_US = 1_200_000
BOUND = 18


def us():
    return time.monotonic_ns() // 1000


def wait(test, until, label):
    while not test():
        check(us() < until, f"missing {label}")
        time.sleep(0.004)


def record(path, name):
    return fields((path / name).read_text())


def arm(path, created, case):
    timer = f"s8d{path.name}"
    delay = 3_000_000 if case == "exit0" else START_US
    begin = us()
    command(
        "systemd-run",
        "--quiet",
        "--collect",
        "--unit",
        timer,
        f"--working-directory={path}",
        f"--on-active={delay}us",
        "--timer-property=AccuracySec=1ms",
        "--timer-property=RemainAfterElapse=no",
        "-p",
        "Type=oneshot",
        "-p",
        "Restart=on-failure",
        "-p",
        "RestartSec=50ms",
        "-p",
        "StartLimitBurst=2",
        "-p",
        "StartLimitIntervalSec=30s",
        "-p",
        "TimeoutStartSec=2s",
        "-p",
        "TimeoutStopSec=1s",
        "-p",
        "TasksMax=16",
        "-p",
        "MemoryMax=32M",
        "-p",
        "LimitCORE=0",
        "-E",
        f"STAGE1_ID={path.name}",
        "-E",
        f"STAGE1_CASE={case}",
        BIN,
        "expire",
    )
    state = fields(command("systemctl", "show", f"{timer}.timer", "-p", "ActiveState,SubState,Triggers"))
    check(state == dict(ActiveState="active", SubState="waiting", Triggers=f"{timer}.service"), state)
    bus = command(
        "busctl",
        "get-property",
        "org.freedesktop.systemd1",
        f"/org/freedesktop/systemd1/unit/{timer}_2etimer",
        "org.freedesktop.systemd1.Timer",
        "NextElapseUSecMonotonic",
    )
    deadline = int(bus.removeprefix("t "))
    check(begin + delay <= deadline <= us() + delay and deadline > us(), "timer schedule")
    with (path / "armed").open("x") as f:
        f.write(created + f"timer={timer}.timer\ndeadline={deadline}\n")
        f.flush()
        os.fsync(f.fileno())


def leave_no_units(names):
    """An emergency stop invalidates the run. Never select a unit by wildcard."""
    for name in names:
        subprocess.run(["systemctl", "stop", name], timeout=12, check=False)


class Attempt:
    def __init__(self, case, batch, profile, workload=None):
        self.case = case
        token = uuid.uuid4().hex
        self.path = path = BASE / token
        self.unit = f"skifflet-{token}.service"
        self.node = Path("/sys/fs/cgroup/skifflet.slice") / self.unit
        self.timer = f"s8d{token}"
        self.names = [self.unit, self.timer + ".timer", self.timer + ".service"]
        path.mkdir(mode=0o700)
        mode = "force" if case.startswith("slow-") else "exit0" if case == "race" else case
        config = s.prepare(path, mode, token, profile)
        self.begin = us()
        self.until = self.begin + BOUND * 1_000_000
        self.workload = workload or uuid.uuid4().hex
        save(
            path / "intent",
            dict(
                batch=batch,
                case=case,
                invocation=token,
                boot=BOOT,
                workload=self.workload,
                instance=uuid.uuid4().hex,
                revision=HERE.name,
                config=config,
                fixture=profile["fixture"],
                begin=self.begin,
            ),
        )
        self.env = dict(STAGE1_ID=token, STAGE1_CASE=case, STAGE1_FIXTURE=profile["fixture"])
        self.safety = threading.Timer(BOUND, self.abort)

    def abort(self):
        save(self.path / "emergency", dict(at=us()))
        leave_no_units(self.names)

    def await_file(self, name):
        wait((self.path / name).is_file, self.until, name)
        return record(self.path, name)

    def launch(self):
        self.safety.start()
        path, unit, case = self.path, self.unit, self.case
        props = [
            v
            for v in s.PROPERTIES
            if not v.startswith(("ExecStop", "RuntimeMaxSec=", "TimeoutStopSec="))
        ]
        props += [f"ReadWritePaths={self.node}", "TimeoutStopSec=1200ms", f"ExecStopPost={BIN} post"]
        if case.endswith("-observed"):
            props.append(f"ExecStop={BIN} stop")
        args = [
            "systemd-run",
            "--quiet",
            "--no-block",
            "--unit",
            unit,
            "--slice=skifflet.slice",
            f"--working-directory={path}",
        ]
        for k, v in self.env.items():
            args.extend(("-E", f"{k}={v}"))
        for prop in props:
            args.extend(("-p", prop))
        command(*args, BIN)
        launch = self.await_file("launcher")
        self.manager = launch["manager"]
        self.env["INVOCATION_ID"] = self.manager
        child = self.await_file("created")
        pid, parent = int(child["pid"]), int(launch["pid"])
        self.pid = pid
        self.proc = Path(f"/proc/{pid}")
        state = json.loads((path / "runtime" / path.name / "state.json").read_text())
        check(
            state["status"] == "created"
            and state["pid"] == pid
            and state["id"] == path.name
            and state["bundle"] == str(path / "bundle")
            and not state.get("useSystemd"),
            "OCI",
        )
        save(path / "oci", state)
        check(
            child["boot"] == BOOT
            and child["manager"] == self.manager
            and child["invocation"] == path.name,
            "child identity",
        )
        fd = os.pidfd_open(pid)
        try:
            before = s.readback(unit, self.manager, parent, "main", "activating")
            check(
                command("systemctl", "show", unit, "-p", "RuntimeMaxUSec", "--value") == "infinity",
                "unexpected service cap",
            )
            observed = s.observe(pid, child["start"], self.node / "workload", parent)
            check(str(path / "gate") in (self.proc / "maps").read_text(), "missing gate")
            if case != "armfail":
                arm(path, (path / "created").read_text(), case)
            save(path / "checked", dict(manager=before, child=observed, at=us()))
            if case == "armfail":
                return
            check(self.await_file("handoff") == child, "handoff")
            active = s.readback(unit, self.manager, pid, "none", "active")
            check(s.observe(pid, child["start"], self.node / "workload", parent) == observed, "drift")
            check(f"Pid:\t{pid}\n" in Path(f"/proc/self/fdinfo/{fd}").read_text(), "pidfd")
            if case == "cancel":
                subprocess.run([BIN, "cancel"], env=self.env, cwd=path, check=True, timeout=2)
            save(path / "observed", dict(manager=active, at=us()))
        finally:
            os.close(fd)
        if case == "cancel":
            check(self.await_file("refused") == child, "late release")
            self.stop()
        if case in ("claimed", "unclaimed", "retry"):
            wait(
                lambda: not (self.node / "launcher/cgroup.procs").read_text().strip(),
                self.until,
                "launcher loss",
            )
            save(path / "offline", dict(at=us(), pid=pid))
        if case.endswith(("-observed", "-direct")) or case in ("lost", "replacement"):
            wait(lambda: (self.proc / "exe").samefile(s.PAYLOAD), self.until, "payload exec")
            wait(
                lambda: not (self.node / "launcher/cgroup.procs").read_text().strip(),
                self.until,
                "launcher exit",
            )
            self.inspect()
            if case != "replacement":
                if case == "lost":
                    self.await_file("timeout")
                    self.inspect("survived")
                self.stop()

    def inspect(self, label="executing"):
        check((self.proc / "exe").samefile(s.PAYLOAD), "wrong executable")
        check({f.name for f in (self.proc / "fd").iterdir()} == set("012"), "extra fd")
        check(str(self.path / "gate") not in (self.proc / "maps").read_text(), "leaked gate")
        active = s.readback(self.unit, self.manager, self.pid, "none", "active")

        def caught():
            line = next(
                v for v in (self.proc / "status").read_text().splitlines() if v.startswith("SigCgt:")
            )
            return bool(int(line.split()[1], 16) & (1 << 14))

        early = self.case.startswith("slow-")
        if not early:
            wait(caught, self.until, "handler")
        check(caught() != early, "unexpected handler timing")
        save(
            self.path / label,
            dict(
                at=us(),
                handler=not early,
                manager=active,
                start=(self.proc / "stat").read_text().rsplit(") ", 1)[1].split()[19],
            ),
        )

    def stop(self):
        save(self.path / "requested", {"at": us()})
        command("systemctl", "--no-block", "stop", self.unit)

    def result(self):
        result = self.await_file("result")
        check(
            result["manager"] == self.manager
            and result["invocation"] == self.path.name
            and result["boot"] == BOOT
            and result["writer"] == f"0::/skifflet.slice/{self.unit}/.control",
            "writer identity",
        )
        wait(
            lambda: (
                not self.node.exists()
                and not command("systemctl", "list-units", "--all", "--plain", "--no-legend", self.unit)
            ),
            self.until,
            "collection",
        )
        save(self.path / "collected", {"at": us()})

    def finish(self):
        path = self.path
        if self.case != "armfail":
            self.await_file("timeout")
        wait(
            lambda: (
                not command("systemctl", "list-units", "--all", "--plain", "--no-legend", *self.names)
                and not Path(f"/sys/fs/cgroup/system.slice/{self.timer}.service").exists()
            ),
            self.until,
            "timer collection",
        )
        check(not self.proc.exists() and not self.node.exists(), "residual pid or cgroup")
        log = command("journalctl", "--no-pager", "-o", "cat", f"_SYSTEMD_INVOCATION_ID={self.manager}")
        markers = sorted(m for m in log.splitlines() if m.startswith("stage1 "))
        subprocess.run([BIN, "cleanup"], check=True, timeout=5, cwd=path, env=self.env)
        check(not any((path / "runtime").iterdir()), "residual runtime")
        save(
            path / "final",
            dict(
                end=us(),
                markers=markers,
                gate=struct.unpack("=III", (path / "gate").read_bytes()[:12]),
                empty=True,
            ),
        )
        return verify(path)


def run(case, batch, profile):
    first = Attempt(case, batch, profile)
    attempts = [first]
    try:
        first.launch()
        first.result()
        if case == "exit0":
            new = Attempt("replacement", batch, profile, first.workload)
            attempts.append(new)
            new.launch()
            first.await_file("timeout")
            new.await_file("timeout")
            new.inspect("survived")
            save(new.path / "previous", dict(invocation=first.path.name))
            new.stop()
            new.result()
        return [(a.path.name, a.finish()) for a in attempts]
    except BaseException:
        for a in attempts:
            print(f"FAILED {a.case} {a.path.name}", flush=True)
            leave_no_units(a.names)
        raise
    finally:
        for a in attempts:
            a.safety.cancel()
            a.safety.join()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=("smoke", "series"))
    ap.add_argument("--jobs", choices=range(1, 9), type=int, default=1)
    args = ap.parse_args()
    os.umask(0o077)
    check(HERE == Path("/opt/skifflet-stage8") / HERE.name, "installation path")
    manifest = "".join(f"{digest(HERE / f)}  {f}\n" for f in INPUTS)
    check(hashlib.sha256(manifest.encode()).hexdigest() == HERE.name, "unreviewed input")
    BASE.mkdir(mode=0o700, exist_ok=True)
    lock = os.open(BASE, os.O_DIRECTORY)
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    profile = s.preflight()
    batch = uuid.uuid4().hex
    save(BASE / f"{batch}.json", dict(mode=args.mode, revision=HERE.name, jobs=args.jobs, **profile))
    print(batch, flush=True)
    records = []
    with concurrent.futures.ThreadPoolExecutor(args.jobs) as pool:
        for n in range(100 if args.mode == "series" else 1):
            for group in pool.map(lambda case: run(case, batch, profile), CASES):
                records.extend(group)
            save(BASE / f"{batch}-{n}.json", [name for name, _ in records[-(len(CASES) + 1) :]])
            print(f"PASS round {n + 1}", flush=True)
    write_csv([row for _, row in records], sys.stdout)


if __name__ == "__main__":
    main()
