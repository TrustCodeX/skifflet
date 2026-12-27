#!/usr/bin/env python3
"""Stage 0 only. Run as root on a dedicated, disposable Debian 13 test VM."""
import argparse
import concurrent.futures
import fcntl
import grp
import hashlib
import json
import os
from pathlib import Path
import platform
import pwd
import shutil
import subprocess
import time
import uuid

BASE = Path("/var/lib/skifflet-stage0")
BIN = Path("/opt/skifflet-stage0/skifflet-stage0")
BOOT = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
CASES = ("exit0", "exit42", "before", "waiting", "ready", "after0", "after42", "stop")
PROPERTIES = (
    "Type=notify", "NotifyAccess=main", "Restart=no", "KillMode=mixed",
    "TimeoutStartSec=15s", "TimeoutStopSec=5s", "RuntimeMaxSec=20s",
    "CollectMode=inactive-or-failed", "Delegate=cpu memory pids", "DelegateSubgroup=launcher",
    "MemoryMax=256M", "TasksMax=128", "CPUQuota=100%", "LimitCORE=0",
    "StandardInput=null", "StandardOutput=journal", "StandardError=journal",
    f"ExecStopPost={BIN} post",
)
LIMITS = {"cpu.max": "50000 100000", "memory.max": "67108864", "pids.max": "32"}
MARKERS = ["stage0 out 1", "stage0 err 1"]


def check(ok, detail):
    if not ok:
        raise RuntimeError(detail)


def command(*args):
    return subprocess.run(args, check=True, text=True, stdout=subprocess.PIPE, timeout=25).stdout.strip()


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def save(path, obj):
    tmp = path.with_name(f".{path.name}.tmp")
    with tmp.open("x") as f:
        json.dump(obj, f, sort_keys=True)
        f.flush()
        os.fsync(f.fileno())
    os.link(tmp, path)
    tmp.unlink()
    fd = os.open(path.parent, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def fields(data):
    return dict(line.split("=", 1) for line in data.splitlines())


def preflight():
    check(os.getuid() == 0 and platform.machine() == "x86_64", "requires root on x86-64")
    check(Path("/etc/debian_version").read_text().startswith("13."), "Debian 13 required")
    check(command("systemd-detect-virt", "--vm") != "none", "requires disposable VM")
    check(Path("/proc/1/comm").read_text().strip() == "systemd", "requires systemd PID 1")
    version = command("systemctl", "--version").splitlines()[0]
    check(version.startswith("systemd 257 ") and platform.release().startswith("6.12."), version)
    check(command("stat", "-fc", "%T", "/sys/fs/cgroup") == "cgroup2fs", "requires cgroup v2")
    controllers = Path("/sys/fs/cgroup/cgroup.controllers").read_text().split()
    check({"cpu", "memory", "pids"} <= set(controllers), controllers)
    check(shutil.disk_usage(BASE).free > 1 << 30, "need 1 GiB of evidence headroom")
    for lookup in (pwd.getpwuid, grp.getgrgid):
        try:
            lookup(65532)
        except KeyError:
            continue
        raise RuntimeError("fixture identity in use")
    for path in (BIN, Path(__file__), BASE):
        for p in (path, *path.parents):
            st = p.lstat()
            check(not p.is_symlink() and st.st_uid == 0 and not st.st_mode & 0o022, f"unsafe path {p}")
    check(command("systemctl", "is-active", "systemd-journald") == "active", "journal unavailable")
    return dict(kernel=platform.release(), systemd=version, controllers=controllers,
                cpus=os.cpu_count(), binary=digest(BIN), driver=digest(__file__), properties=PROPERTIES,
                boot=BOOT, limits=LIMITS, filesystem=command("stat", "-fc", "%T", BASE))


def observe(pid, start, leaf, launcher):
    proc = Path(f"/proc/{pid}")
    status = dict(line.split(":", 1) for line in (proc / "status").read_text().splitlines())
    check(status["PPid"].strip() == "1" and status["NSpid"].split() == [str(pid), "1"], "wrong parent")
    check((proc / "stat").read_text().rsplit(") ", 1)[1].split()[19] == start, "PID reused")
    for key in ("Uid", "Gid"):
        check(status[key].split() == ["65532"] * 4, key)
    check(not status["Groups"].strip(), "supplementary groups")
    for key in ("CapInh", "CapPrm", "CapEff", "CapBnd", "CapAmb"):
        check(int(status[key], 16) == 0, key)
    check(status["NoNewPrivs"].strip() == "1" and status["Seccomp"].strip() == "2", "sandbox")
    for ns in ("pid", "net", "ipc", "mnt", "uts"):
        check(not (proc / "ns" / ns).samefile(f"/proc/{launcher}/ns/{ns}"), f"shared {ns}")
    mounts = (proc / "mountinfo").read_text().splitlines()
    table = {line.split()[4]: set(line.split()[5].split(",")) for line in mounts}
    check(len(mounts) == 2 and set(table) == {"/", "/tmp"} and "ro" in table["/"], mounts)
    check(all(" - tmpfs " in line for line in mounts), "unexpected filesystem")
    check({"nodev", "nosuid", "noexec"} <= table["/tmp"] and "size=8192k" in "\n".join(mounts), mounts)
    descriptors = {f.name: os.readlink(f) for f in (proc / "fd").iterdir()}
    check(set(descriptors) == set("0123") and descriptors["0"] == "/dev/null", descriptors)
    for fd in ("1", "2"):
        check(descriptors[fd] == os.readlink(f"/proc/{launcher}/fd/{fd}"), "changed stream")
    check((leaf / "cgroup.procs").read_text().split() == [str(pid)], "membership")
    check(not (leaf.parent / "cgroup.procs").read_text(), "busy delegation root")
    for key, limit in LIMITS.items():
        check((leaf / key).read_text().strip() == limit, key)
    for key, limit in {"pids.max": "128", "memory.max": "268435456", "cpu.max": "100000 100000"}.items():
        check((leaf.parent / key).read_text().strip() == limit, f"unit {key}")
    return dict(ppid=1, start=start, pid=pid, descriptors=descriptors, mounts=mounts)


def readback(unit, manager, pid, access, state):
    props = fields(command("systemctl", "show", "-p",
        "MainPID,InvocationID,ActiveState,NotifyAccess,ControlGroup,Restart,CollectMode,KillMode", unit))
    check(props == dict(MainPID=str(pid), InvocationID=manager, ActiveState=state, NotifyAccess=access,
                        ControlGroup=f"/skifflet.slice/{unit}", Restart="no",
                        CollectMode="inactive-or-failed", KillMode="mixed"), props)
    return props


def trial(case, series, binary):
    token = uuid.uuid4().hex
    unit = f"skifflet-{token}.service"
    path = BASE / token
    node = Path("/sys/fs/cgroup/skifflet.slice") / unit
    path.mkdir(mode=0o700)
    (path / "root").mkdir()
    name = {"after0":"exit0", "after42":"exit42"}.get(case, case)
    save(path / "intent", dict(run=series, invocation=token, boot=BOOT, unit=unit,
        service=["example.test", "lab", "fixtures", name], revision="stage0-v1",
        workload=uuid.uuid4().hex, reserved_instance=uuid.uuid4().hex, case=case, binary=binary))
    check(digest(BIN) == binary, "binary changed")
    launch = ["systemd-run", "--no-block", "--quiet", "--unit", unit, "--slice=skifflet.slice",
              f"--working-directory={path}", f"-E", f"STAGE0_ID={token}", "-E", f"STAGE0_CASE={case}"]
    for prop in PROPERTIES:
        launch += ["-p", prop]
    deadline = time.monotonic() + 36

    def wait(condition, label):
        while not condition():
            if time.monotonic() > deadline or (label not in ("result", "collection") and (path/"result").exists()):
                raise RuntimeError(f"missing {label}")
            time.sleep(0.005)

    def record(key):
        wait((path / key).exists, key)
        data = fields((path / key).read_text())
        check(data["invocation"] == token and data["boot"] == BOOT, "identity")
        return data

    try:
        command(*launch, BIN)
        launch_info = record("launcher")
        manager = launch_info["manager"]
        launcher = int(launch_info["pid"])
        if case != "before":
            child = record("created")
            pid = int(child["pid"])
            check(child["manager"] == manager and pid != launcher, "creation identity")
            fd = os.pidfd_open(pid)
            try:
                before = readback(unit, manager, launcher, "main", "activating")
                observed = observe(pid, child["start"], node / "workload", launcher)
                save(path / "checked", dict(manager=before, child=observed))
                if case != "waiting":
                    check(record("handoff") == child, "handoff identity")
                    after = readback(unit, manager, pid, "none", "active")
                    check(observe(pid, child["start"], node / "workload", launcher) == observed, "drift")
                    check(f"Pid:\t{pid}\n" in Path(f"/proc/self/fdinfo/{fd}").read_text(), "dead pidfd")
                    save(path / "observed", after)
            finally:
                os.close(fd)
            if case == "stop":
                command("systemctl", "--no-block", "stop", unit)
            elif case in ("term", "force"):
                wait(lambda: not (node / "launcher/cgroup.procs").read_text().strip(), "launcher exit")
                check((node / "workload/cgroup.procs").read_text().strip() == str(pid), "not detached")
                readback(unit, manager, pid, "none", "active")
                command("systemctl", "--no-block", "stop", unit)
        wait((path / "result").exists, "result")
        wait(lambda: not node.exists() and not command("systemctl", "list-units", "--all",
            "--plain", "--no-legend", unit), "collection")
        # Read the independent writer's evidence only after the manager has collected the service.
        result = record("result")
        check(result["manager"] == manager and result["writer"].startswith(f"0::/skifflet.slice/{unit}/")
              and "/workload" not in result["writer"], result)
        kind = (result["result"], result["kind"], result["status"])
        validate(case, kind)
        messages = command("journalctl", "--no-pager", "-o", "cat", f"_SYSTEMD_INVOCATION_ID={manager}")
        markers = [s for s in messages.splitlines() if s.startswith("stage0 ")]
        released = case not in ("before", "waiting", "ready", "probe") and kind[2] != "124"
        check(sorted(markers) == (sorted(MARKERS) if released else []), (case, markers, messages[-300:]))
        check((path / "start").exists() == (released or case == "stop"), "unexpected start intent")
        summary = dict(case=case, result=kind, streams=len(markers), collected=True)
        save(path / "verified", summary)
        return summary
    except Exception:
        print(f"FAILED {case} {unit} evidence {path}", flush=True)
        raise


def validate(case, kind):
    expected = {
        "before": ("signal", "killed", "KILL"), "waiting": ("signal", "killed", "KILL"),
        "probe": ("exit-code", "exited", "125"), "ready": ("exit-code", "exited", "125"),
        "force": ("timeout", "killed", "KILL"),
    }
    if case == "stop" and kind == ("exit-code", "exited", "124"):
        return
    default = ("exit-code", "exited", "42") if case.endswith("42") else ("success", "exited", "0")
    check(kind == expected.get(case, default), (case, kind))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["probe", "smoke", "series"])
    parser.add_argument("--jobs", type=int, choices=range(1, 5), default=1)
    parser.add_argument("--binary-sha256", required=True)
    args = parser.parse_args()
    os.umask(0o077)
    BASE.mkdir(mode=0o700, exist_ok=True)
    lock = os.open(BASE, os.O_DIRECTORY)
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    profile = preflight()
    check(profile["binary"] == args.binary_sha256, "reviewed binary hash mismatch")
    series = uuid.uuid4().hex
    log = BASE / f"{series}.jsonl"
    save(BASE / f"{series}.json", dict(**profile, mode=args.mode, jobs=args.jobs))
    print(f"Run {series} on {profile['kernel']} with {profile['systemd']}", flush=True)

    def run(case):
        return trial(case, series, profile["binary"])

    with log.open("x") as out:
        def report(row):
            print(json.dumps(row), file=out, flush=True)
        report(run("probe"))
        print("PASS preflight and closed gate", flush=True)
        if args.mode == "probe":
            return
        for case in (*CASES, "term", "force"):
            report(run(case))
            print(f"PASS {case}", flush=True)
        if args.mode == "series":
            with concurrent.futures.ThreadPoolExecutor(args.jobs) as pool:
                for n in range(100):
                    for row in pool.map(run, CASES):
                        report(row)
                    if (n + 1) % 10 == 0:
                        print(f"PASS {n+1}/100 rounds", flush=True)


if __name__ == "__main__":
    main()
