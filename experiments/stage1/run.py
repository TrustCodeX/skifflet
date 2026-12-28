#!/usr/bin/env python3
"""Stage 1 only. Run as root on a dedicated, disposable Debian 13 test VM."""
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
import stat
import subprocess
import time
import uuid

BASE = Path("/var/lib/skifflet-stage1")
BIN = Path("/opt/skifflet-stage1/skifflet-stage1")
BOOT = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
CASES = ("exit0", "exit42", "before", "waiting", "ready", "after0", "after42", "stop")
PAYLOAD = BIN.parent / "fixture"
TEMPLATE = BIN.parent / "config.template.json"
PROPERTIES = (
    "Type=notify", "NotifyAccess=main", "Restart=no", "KillMode=mixed",
    "TimeoutStartSec=15s", "TimeoutStopSec=5s", "RuntimeMaxSec=6s",
    "CollectMode=inactive-or-failed", "Delegate=cpu memory pids", "DelegateSubgroup=launcher",
    "MemoryMax=256M", "TasksMax=128", "CPUQuota=100%", "LimitCORE=0",
    "ReadOnlyPaths=/sys/fs/cgroup", "StandardInput=null", "StandardOutput=journal", "StandardError=journal",
    f"ExecStop={BIN} stop", f"ExecStopPost={BIN} post",
)
LIMITS = {"cpu.max": "50000 100000", "memory.max": "67108864", "pids.max": "32"}
MARKERS = ["stage1 out 1", "stage1 err 1"]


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
    for path in (BIN, PAYLOAD, TEMPLATE, Path(__file__), BASE):
        for p in (path, *path.parents):
            st = p.lstat()
            check(not p.is_symlink() and st.st_uid == 0 and not st.st_mode & 0o022, f"unsafe path {p}")
    check(command("systemctl", "is-active", "systemd-journald") == "active", "journal unavailable")
    return dict(kernel=platform.release(), systemd=version, controllers=controllers,
                cpus=os.cpu_count(), binary=digest(BIN), driver=digest(__file__), properties=PROPERTIES,
                fixture=digest(PAYLOAD), template=digest(TEMPLATE), boot=BOOT, limits=LIMITS, filesystem=command("stat", "-fc", "%T", BASE))


def observe(pid, start, leaf, launcher, *, custom=False, console=None):
    proc = Path(f"/proc/{pid}")
    status = dict(line.split(":", 1) for line in (proc / "status").read_text().splitlines())
    check(status["PPid"].strip() == "1" and status["NSpid"].split() == [str(pid), "1"], "wrong parent")
    check((proc / "stat").read_text().rsplit(") ", 1)[1].split()[19] == start, "PID reused")
    packages = bool(console and console.mirror)
    for key in ("Uid", "Gid"):
        check(status[key].split() == ["0" if packages else "65532"] * 4, key)
    check(not status["Groups"].strip(), "supplementary groups")
    for key in ("CapInh", "CapPrm", "CapEff", "CapBnd", "CapAmb"):
        check(int(status[key], 16) == 0, key)
    check(status["NoNewPrivs"].strip() == "1" and status["Seccomp"].strip() == "2", "sandbox")
    for ns in ("pid", "net", "ipc", "mnt", "uts", "cgroup"):
        check(not (proc / "ns" / ns).samefile(f"/proc/{launcher}/ns/{ns}"), f"shared {ns}")
    mounts = (proc / "mountinfo").read_text().splitlines()
    table = {line.split()[4]: set(line.split()[5].split(",")) for line in mounts}
    expected = {"/", "/tmp", "/dev", "/proc"}
    if console:
        expected.update(("/dev/pts", "/dev/console"))
    check(set(table) == expected and ("rw" if packages else "ro") in table["/"], mounts)
    check({"nodev", "nosuid", "noexec", "ro"} <= table["/proc"], mounts)
    check(any(" - proc " in line and "subset=pid" in line for line in mounts), "unrestricted procfs")
    if custom:
        dev = proc / "root/dev"
        info = dev.stat()
        check(info.st_uid == 0 and stat.S_IMODE(info.st_mode) == 0o555, "unsafe device directory")
        check({"nosuid", "noexec"} <= table["/dev"] and "nodev" not in table["/dev"], mounts)
        allowed = {"null": 3, "zero": 5, "urandom": 9}
        nodes = {p.name: p.lstat() for p in dev.iterdir() if not p.is_symlink()}
        if console:
            console.check_devices(nodes, mounts, proc)
        check(set(nodes) == set(allowed) | {"full", "tty", "random"}, "unexpected device nodes")
        for name, minor in allowed.items():
            st = nodes[name]
            check(stat.S_ISCHR(st.st_mode) and st.st_rdev == os.makedev(1, minor)
                  and st.st_uid == 0 and stat.S_IMODE(st.st_mode) == 0o666, "device mismatch")
    else:
        check("ro" in table["/dev"], "writable devices")
    for name in ("full", "tty", "random"):
        st = (proc / "root/dev" / name).stat()
        check(st.st_uid == (65534 if packages else 0) and st.st_mode & 0o777 == 0, "unexpected device permissions")
    check("memfd:stage1" in os.readlink(proc / "exe"), "unprotected waiting init")
    check({"nodev", "nosuid", "noexec"} <= table["/tmp"] and "size=8192k" in "\n".join(mounts), mounts)
    descriptors = {f.name: os.readlink(f) for f in (proc / "fd").iterdir()}
    if not console:
        check(descriptors["0"] == "/dev/null", descriptors)
    for fd in set(descriptors) - set("012"):
        flags = (proc / "fdinfo" / fd).read_text().split("flags:")[1].split()[0]
        check(int(flags, 8) & os.O_CLOEXEC, ("non-CLOEXEC", fd, descriptors[fd]))
    if not console:
        for fd in ("1", "2"):
            check(descriptors[fd] == os.readlink(f"/proc/{launcher}/fd/{fd}"), "changed stream")
    check((leaf / "cgroup.procs").read_text().split() == [str(pid)], "membership")
    check(not (leaf.parent / "cgroup.procs").read_text(), "busy delegation root")
    for key, limit in LIMITS.items():
        check((leaf / key).read_text().strip() == limit, key)
    for key, limit in {"pids.max": "128", "memory.max": "268435456", "cpu.max": "100000 100000"}.items():
        check((leaf.parent / key).read_text().strip() == limit, f"unit {key}")
    check((leaf.parent / "launcher/cgroup.procs").read_text().split() == [str(launcher)], "helper")
    boundaries = [line.split()[4:6] for line in Path(f"/proc/{launcher}/mountinfo").read_text().splitlines()
                  if " - cgroup2 " in line]
    check([p for p, flags in boundaries if "rw" in flags.split(",")] == [str(leaf.parent)], boundaries)
    check(any(p == "/sys/fs/cgroup" and "ro" in flags.split(",") for p, flags in boundaries), boundaries)
    return dict(ppid=1, start=start, pid=pid, descriptors=descriptors, mounts=mounts)


def readback(unit, manager, pid, access, state):
    props = fields(command("systemctl", "show", "-p",
        "MainPID,InvocationID,ActiveState,NotifyAccess,ControlGroup,Restart,CollectMode,KillMode", unit))
    check(props == dict(MainPID=str(pid), InvocationID=manager, ActiveState=state, NotifyAccess=access,
                        ControlGroup=f"/skifflet.slice/{unit}", Restart="no",
                        CollectMode="inactive-or-failed", KillMode="mixed"), props)
    return props


def prepare(path, case, token, profile):
    mode = {"exit0": "exit0", "exit42": "exit42", "after0": "exit0",
            "after42": "exit42", "force": "force"}.get(case, "term")
    check(digest(TEMPLATE) == profile["template"], "policy changed")
    bundle = path / "bundle"
    root = bundle / "rootfs"
    root.mkdir(parents=True)
    for name in ("proc", "tmp", "dev"):
        (root / name).mkdir()
        (root / name).chmod(0o555)
    os.link(PAYLOAD, root / "fixture")
    check(digest(root / "fixture") == profile["fixture"], "fixture changed")
    root.chmod(0o555)
    config = bundle / "config.json"
    config.write_text(TEMPLATE.read_text().replace("@MODE@", mode).replace("@ID@", token))
    config.chmod(0o444)
    bundle.chmod(0o555)
    (path / "runtime").mkdir()
    return digest(config)


def trial(case, series, profile, *, image=None):
    custom = case in ("alpine", "busybox", "alpine-tty", "alpine-net")
    check((case == "hello-world" or custom) == (image is not None), "wrong workload profile")
    console = image.console if custom else None
    check(bool(console) == (case in ("alpine-tty", "alpine-net")), "terminal profile mismatch")
    mirror = console.mirror if console else None
    check(bool(mirror) == (case == "alpine-net"), "package profile mismatch")
    binary = profile["binary"]
    token = uuid.uuid4().hex
    unit = f"skifflet-{token}.service"
    path = BASE / token
    node = Path("/sys/fs/cgroup/skifflet.slice") / unit
    path.mkdir(mode=0o700)
    config = (prepare(path, case, token, profile) if image is None else
              image.prepare(path, token, profile, TEMPLATE))
    name = {"after0":"exit0", "after42":"exit42"}.get(case, case)
    save(path / "intent", dict(run=series, invocation=token, boot=BOOT, unit=unit,
        service=["example.test", "lab", "fixtures", name], revision="stage1-v1",
        workload=uuid.uuid4().hex, reserved_instance=uuid.uuid4().hex, case=case, binary=binary, config=config, fixture=profile["fixture"]))
    check(digest(BIN) == binary, "binary changed")
    launch = ["systemd-run", "--no-block", "--quiet", "--unit", unit, "--slice=skifflet.slice",
              f"--working-directory={path}", f"-E", f"STAGE1_ID={token}", "-E", f"STAGE1_CASE={case}"]
    launch += ["-E", f"STAGE1_FIXTURE={profile['fixture']}", "-p", f"ReadWritePaths={node}"]
    properties = PROPERTIES
    if custom:
        # Keep caller-controlled bytes away from control records. The OCI file
        # size limit bounds each stream, including one byte to detect overflow.
        properties = [p for p in PROPERTIES if not p.startswith(("StandardOutput=", "StandardError=", "ExecStop="))]
        if console:
            properties = [p for p in properties if not p.startswith("RuntimeMaxSec=")]
            properties += ["RuntimeMaxSec=600s", "StandardOutput=null", "StandardError=journal"]
        else:
            properties += [f"StandardOutput=file:{path}/stdout", f"StandardError=file:{path}/stderr"]
    for prop in properties:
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
            runtime = path / "runtime" / token
            state = json.loads((runtime / "state.json").read_text())
            check(state["status"] == "created" and state["id"] == token and state["pid"] == pid, state)
            check(not state.get("useSystemd") and state["bundle"] == str(path / "bundle"), "wrong state")
            check(json.loads((runtime / "youki_config.json").read_text())["cgroup_path"] ==
                  f"/skifflet.slice/{unit}/workload", "unexpected cgroup")
            save(path / "oci", state)
            fd = os.pidfd_open(pid)
            try:
                before = readback(unit, manager, launcher, "main", "activating")
                if console:
                    console.receive(launcher)
                if mirror:
                    mirror.start(pid)
                observed = observe(pid, child["start"], node / "workload", launcher, custom=custom, console=console)
                save(path / "checked", dict(manager=before, child=observed))
                if case != "waiting":
                    check(record("handoff") == child, "handoff identity")
                    after = readback(unit, manager, pid, "none", "active")
                    check(observe(pid, child["start"], node / "workload", launcher, custom=custom, console=console)
                          == observed, "drift")
                    check(f"Pid:\t{pid}\n" in Path(f"/proc/self/fdinfo/{fd}").read_text(), "dead pidfd")
                    save(path / "observed", after)
            finally:
                os.close(fd)
            if console:
                try:
                    overflow = console.relay()
                finally:
                    if mirror:
                        mirror.stop()
                if overflow:
                    command("systemctl", "--no-block", "stop", unit)
                deadline = time.monotonic() + 15
            elif case == "stop":
                command("systemctl", "--no-block", "stop", unit)
            elif case in ("term", "force"):
                wait(lambda: not (node / "launcher/cgroup.procs").read_text().strip(), "launcher exit")
                check((node / "workload/cgroup.procs").read_text().strip() == str(pid), "not detached")
                wait(lambda: os.path.samefile(f"/proc/{pid}/exe", PAYLOAD), "payload exec")
                check(set(p.name for p in Path(f"/proc/{pid}/fd").iterdir()) == set("012"), "exec fds")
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
        if not custom:
            validate(case, kind)
        released = case not in ("before", "waiting", "ready", "probe")
        if image is None:
            messages = command("journalctl", "--no-pager", "-o", "cat", f"_SYSTEMD_INVOCATION_ID={manager}")
            markers = [s for s in messages.splitlines() if s.startswith("stage1 ")]
            check(sorted(markers) == (sorted(MARKERS) if released else []), (case, markers, messages[-300:]))
        elif custom:
            markers = image.collect(path, kind)
        else:
            command("journalctl", "--sync")
            messages = command("journalctl", "--no-pager", "-o", "json", "_TRANSPORT=stdout",
                               f"_SYSTEMD_INVOCATION_ID={manager}", f"_SYSTEMD_UNIT={unit}")
            markers = [image.verify_output(messages)]
        check((path / "start").exists() == released, "unexpected start intent")
        if case in ("stop", "term", "force", "ready"):
            boundary = fields((path / "stop").read_text())
            expected = {"ready": "deadline", "force": "ignored"}.get(case, "caught")
            check(boundary["manager"] == manager and boundary["pid"] == str(pid)
                  and boundary["disposition"] == expected, boundary)
        check(result["writer"] == f"0::/skifflet.slice/{unit}/.control", "writer placement")
        if case != "before":
            check(not Path(f"/proc/{pid}").exists(), "init still present or PID reused")
            subprocess.run([BIN, "cleanup"], check=True, timeout=5, cwd=path,
                           env={"STAGE1_ID": token, "INVOCATION_ID": manager})
        check(not any((path / "runtime").iterdir()), "runtime state remains")
        summary = dict(case=case, result=kind, streams=len(markers), collected=True, cleaned=True)
        save(path / "verified", summary)
        return summary
    except Exception:
        print(command("journalctl", "--no-pager", "-o", "cat", "-u", unit, "-n", "15"), flush=True)
        print(f"FAILED {case} {unit} evidence {path}", flush=True)
        raise


def validate(case, kind):
    expected = {
        "before": ("signal", "killed", "KILL"), "waiting": ("signal", "killed", "KILL"),
        "probe": ("signal", "killed", "KILL"), "ready": ("timeout", "killed", "KILL"),
        "force": ("timeout", "killed", "KILL"),
    }
    default = ("exit-code", "exited", "42") if case.endswith("42") else ("success", "exited", "0")
    check(kind == expected.get(case, default), (case, kind))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["probe", "smoke", "series"])
    parser.add_argument("--jobs", type=int, choices=range(1, 9), default=1)
    parser.add_argument("--binary-sha256", required=True)
    parser.add_argument("--fixture-sha256", required=True)
    parser.add_argument("--template-sha256", required=True)
    args = parser.parse_args()
    os.umask(0o077)
    BASE.mkdir(mode=0o700, exist_ok=True)
    lock = os.open(BASE, os.O_DIRECTORY)
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    profile = preflight()
    check(profile["binary"] == args.binary_sha256, "reviewed binary hash mismatch")
    check(profile["fixture"] == args.fixture_sha256 and profile["template"] == args.template_sha256,
          "reviewed bundle digest mismatch")
    series = uuid.uuid4().hex
    log = BASE / f"{series}.jsonl"
    save(BASE / f"{series}.json", dict(**profile, mode=args.mode, jobs=args.jobs))
    print(f"Run {series} on {profile['kernel']} with {profile['systemd']}", flush=True)

    def run(case):
        return trial(case, series, profile)

    with log.open("x") as out:
        def report(row):
            print(json.dumps(row), file=out, flush=True)
        report(run("probe"))
        print("PASS preflight and cancelled OCI create", flush=True)
        if args.mode == "probe":
            return
        for case in (*CASES, "term", "force"):
            report(run(case))
            print(f"PASS {case}", flush=True)
        if args.mode == "series":
            with concurrent.futures.ThreadPoolExecutor(args.jobs) as pool:
                for n in range(10):
                    for row in pool.map(run, CASES * 10):
                        report(row)
                    print(f"PASS {(n+1)*10}/100 rounds", flush=True)


if __name__ == "__main__":
    main()
