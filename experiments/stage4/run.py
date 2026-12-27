"""Privileged stage 4 driver for a disposable Debian guest. Never requests a reboot."""
from contextlib import contextmanager
import fcntl
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import select
import signal
import subprocess
import sys
import time
import uuid


def module(name, source):
    spec = importlib.util.spec_from_file_location(name, source)
    obj = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(obj)
    return obj


HERE = Path("/opt/skifflet-stage4")
TOOLS = HERE / "tools"
TRACE = TOOLS / "strace"
audit = module("audit", HERE / "audit.py")
s1 = module("stage1", Path("/opt/skifflet-stage1/run.py"))
s1.BIN = HERE / "launcher"
s1.PAYLOAD = HERE / "fixture"
command, check, save = s1.command, audit.check, s1.save
TRACE_ENV = {"LD_LIBRARY_PATH": str(TOOLS), "PATH": "/usr/bin:/bin"}
SYSCALLS = ("open,openat,openat2,creat,mkdir,mkdirat,rmdir,unlink,unlinkat,rename,renameat,renameat2,"
            "write,writev,pwrite64,truncate,ftruncate")
ROOT = Path("/sys/fs/cgroup/skifflet.slice")


def collected(unit):
    return not command("systemctl", "list-units", "--all", "--no-legend", unit)


def now():
    return time.monotonic_ns() // 1000


def wait(test, name, seconds=8):
    deadline = time.monotonic() + seconds
    while not test():
        check(time.monotonic() < deadline, f"timeout at {name}")
        time.sleep(0.01)


def preflight(expected):
    profile = s1.preflight()
    check(len(Path("/proc/swaps").read_text().splitlines()) == 1, "swap must be off")
    available = next(int(x.split()[1]) for x in Path("/proc/meminfo").read_text().splitlines()
                     if x.startswith("MemAvailable:"))
    check(available >= 2 * 1024 * 1024, "insufficient guest headroom")
    files = [s1.BIN, s1.PAYLOAD, s1.TEMPLATE, Path(s1.__file__), HERE / "run.py", HERE / "audit.py",
             TRACE, *(TOOLS / n for n in ("libunwind.so.8", "libunwind-ptrace.so.0", "libunwind-x86_64.so.8"))]
    check(set(TOOLS.iterdir()) == {p for p in files if p.parent == TOOLS}, "unreviewed tracing library")
    for path in files:
        for p in (path, *path.parents):
            st = p.lstat()
            check(not p.is_symlink() and st.st_uid == 0 and not st.st_mode & 0o022, "unsafe input")
        check(not path.stat().st_mode & 0o222, "mutable input")
    hashes = {str(p): s1.digest(p) for p in files}
    digest = hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()
    if expected == "manifest":
        print(json.dumps(hashes, indent=2))
        print(digest)
        sys.exit(0)
    check(expected == digest, "manifest mismatch")
    check(collected("skifflet*.service"), "busy guest")
    subprocess.run([TRACE, "-V"], env=TRACE_ENV, timeout=3, stdout=subprocess.DEVNULL, check=True)
    props = [v for v in s1.PROPERTIES if not v.startswith(("RuntimeMaxSec=", "ExecStop=","ExecStopPost="))]
    props += [f"ExecStop={s1.BIN} stop", f"ExecStopPost={s1.BIN} post", "LimitCORE=0", "OOMPolicy=continue"]
    profile.update(inputs=hashes, manifest=digest, properties=list(dict.fromkeys(props)))
    return profile


def trace_command(path, phase):
    return [TRACE, "-ff", "-qq", "-yy", "-s", "512", "-e", f"trace={SYSCALLS}", "-o", path / f"{phase}.trace"]


def tracer(pid):
    return int(next(x.split()[1] for x in Path(f"/proc/{pid}/status").read_text().splitlines()
                    if x.startswith("TracerPid:")))


@contextmanager
def setup_trace(path, launcher):
    # The only attach target is the blocked, verified launcher of this trial.
    with subprocess.Popen([*trace_command(path, "setup"), "-p", launcher], env=TRACE_ENV) as proc:
        try:
            wait(lambda: tracer(launcher) == proc.pid, "trace attachment", 2)
            save(path / "traced", True)
            yield
        finally:
            if proc.poll() is None:
                proc.send_signal(signal.SIGINT)
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
                raise


def journal(manager, unit):
    messages = command("journalctl", "--no-pager", "-o", "json", "--output-fields=MESSAGE,_SYSTEMD_UNIT",
                       f"_SYSTEMD_INVOCATION_ID={manager}")
    rows = []
    for line in messages.splitlines():
        row = json.loads(line)
        message = row.get("MESSAGE", "")
        if isinstance(message, str) and message.startswith("stage4 "):
            check(row["_SYSTEMD_UNIT"] == unit, "wrong journal owner")
            rows.append([int(row["__MONOTONIC_TIMESTAMP"]), message])
    return rows


def prepare(path, profile, case, unit):
    path.mkdir(mode=0o700)
    bundle = path / "bundle"
    root = bundle / "rootfs"
    root.mkdir(parents=True)
    for name in ("dev", "proc", "tmp"):
        (root / name).mkdir()
        (root / name).chmod(0o555)
    os.link(s1.PAYLOAD, root / "fixture")
    root.chmod(0o555)
    spec = bundle / "config.json"
    check(s1.digest(s1.TEMPLATE) == profile["template"] and s1.digest(s1.BIN) == profile["binary"]
          and s1.digest(root / "fixture") == profile["fixture"], "input changed")
    spec.write_text(audit.config(s1.TEMPLATE.read_text(), path.name, case))
    spec.chmod(0o444)
    bundle.chmod(0o555)
    (path / "runtime").mkdir()
    save(path / "intent", dict(run=profile["run"], invocation=path.name, unit=unit, boot=profile["boot"],
         service=["example.test", "lab", "fixtures", case], revision="stage4-v1", workload=uuid.uuid4().hex,
         reserved_instance=uuid.uuid4().hex, config=s1.digest(spec), fixture=profile["fixture"], binary=profile["binary"]))


def limits(node):
    for key, expected in audit.LIMITS.items():
        check((node / "workload" / key).read_text().strip() == expected, "limit drift")
    for parent in (node, ROOT):
        for key, minimum in (("memory.max", 268435456), ("pids.max", 128)):
            value = (parent / key).read_text().strip()
            check(value == "max" or int(value) >= minimum, "tight ancestor limit")
        quota, period = (parent / "cpu.max").read_text().split()
        check(quota == "max" or int(quota) >= int(period), "tight CPU ancestor")


class Trial:
    def __init__(self, profile, case, uid):
        self.case, self.uid, self.profile = case, audit.token(uid), profile
        self.unit = f"skifflet-{uid}.service"
        self.node = ROOT / self.unit
        self.path = audit.BASE / uid
        self.fd = None
        self.peak = 0

    def start(self):
        path = self.path
        prepare(path, self.profile, self.case, self.unit)
        lifetime = 120 if self.case == "neighbor" else 25
        cmd = ["systemd-run", "--quiet", "--no-block", "--unit", self.unit, "--slice=skifflet.slice",
               f"--working-directory={path}", "-E", f"STAGE1_ID={self.uid}", "-E", f"STAGE1_CASE={self.case}",
               "-E", f"STAGE1_FIXTURE={self.profile['fixture']}", "-p", f"ReadWritePaths={self.node}",
               "-p", f"RuntimeMaxSec={lifetime}s"]
        for prop in self.profile["properties"]:
            cmd += ["-p", prop]
        command(*cmd, s1.BIN)
        wait((path / "launcher").exists, "launcher")
        launch = audit.record(path / "launcher")
        self.manager = audit.token(launch["manager"])
        parent = launch["pid"]
        check(launch["invocation"] == self.uid and launch["boot"] == s1.BOOT and parent.isdecimal()
              and int(parent) > 1, "launcher identity")
        before = s1.readback(self.unit, self.manager, parent, "main", "activating")
        check((self.node / "launcher/cgroup.procs").read_text().split() == [parent]
              and "memfd:stage1" in os.readlink(f"/proc/{parent}/exe"), "launcher placement")
        with setup_trace(path, parent):
            if self.case in audit.REJECT:
                wait((path / "rejected").exists, "admission refusal")
            else:
                wait((path / "created").exists, "OCI creation")
                child = audit.record(path / "created")
                check(child["manager"] == self.manager and child["invocation"] == self.uid
                      and child["boot"] == s1.BOOT, "creation drift")
                self.child = child
                self.pid = int(child["pid"])
                self.fd = os.pidfd_open(self.pid)
                self.poll = select.poll()
                self.poll.register(self.fd, select.POLLIN)
                state = audit.load(path / "runtime" / self.uid / "state.json")
                check(state["status"] == "created" and state["id"] == self.uid and state["pid"] == self.pid
                      and state["bundle"] == str(path / "bundle") and not state.get("useSystemd"), "OCI drift")
                observed = s1.observe(self.pid, child["start"], self.node / "workload", int(parent))
                save(path / "checked", dict(manager=before, child=observed))
                wait((path / "handoff").exists, "handoff")
        audit.trace(path, "setup", self.unit, self.case)
        if self.case in audit.REJECT:
            return
        check(tracer(parent) == tracer(self.pid) == 0 and not self.poll.poll(0), "tracer or dead init")
        check(audit.record(path / "handoff") == child and
              s1.observe(self.pid, child["start"], self.node / "workload", int(parent)) == observed, "init drift")
        after = s1.readback(self.unit, self.manager, self.pid, "none", "active")
        limits(self.node)
        save(path / "instance", dict(instance=audit.load(path / "intent")["reserved_instance"], child=child))
        save(path / "baseline", {k: (self.node / "workload" / k).read_text() for k in
             ("memory.events.local", "pids.events", "cpu.stat", "cgroup.events")})
        save(path / "observed", after)
        if self.case == "memory":
            return
        marker = "1" if self.case == "neighbor" else audit.MARKER[self.case]
        wait(lambda: any(line == f"stage4 err {marker}" for _, line in journal(self.manager, self.unit)), "execution")
        wait(lambda: not (self.node / "launcher/cgroup.procs").read_text().strip(), "launcher exit")
        self.live()

    def live(self):
        s1.readback(self.unit, self.manager, self.pid, "none", "active")
        proc = Path(f"/proc/{self.pid}")
        stat = (proc / "stat").read_text().rsplit(") ", 1)[1].split()
        check(stat[1] == "1" and stat[19] == self.child["start"] and (proc / "exe").samefile(s1.PAYLOAD)
              and not self.poll.poll(0), "original init missing")
        limits(self.node)
        tasks = (self.node / "workload/cgroup.procs").read_text().split()
        if self.case == "pids":
            self.peak = int((self.node / "workload/pids.current").read_text())
            check(self.peak == len(tasks) == 32 and str(self.pid) in tasks, "unexpected PID occupancy")
        else:
            check(tasks == [str(self.pid)], "unexpected helper")
        return self.child

    def cleanup(self):
        path = self.path
        check(collected(self.unit) and not self.node.exists() and self.poll.poll(0) and
              not Path(f"/proc/{self.pid}").exists(), "cleanup still unsafe")
        if not (path / "runtime" / self.uid).exists():
            check(not any((path / "runtime").iterdir()), "foreign resources")
            return "absent"
        env = dict(TRACE_ENV, STAGE1_ID=self.uid, INVOCATION_ID=self.manager)
        subprocess.run([*trace_command(path, "cleanup"), "-E", "LD_LIBRARY_PATH", s1.BIN, "cleanup"],
                       env=env, cwd=path, timeout=5, check=True)
        return "deleted"

    def finish(self):
        start = now()
        if self.case not in (*audit.REJECT, "memory"):
            self.live()
            command("systemctl", "stop", self.unit)
        wait(lambda: (self.path / "result").exists() and not self.node.exists() and collected(self.unit),
             "unit collection")
        elapsed = now() - start
        check(elapsed <= 10_000_000, "stop deadline exceeded")
        key = audit.identity(self.path, self.profile, self.case)
        result = audit.record(self.path / "result")
        check(all(result[k] == v for k, v in key.items()), "wrong result")
        command("journalctl", "--sync")
        save(self.path / "journal", journal(self.manager, self.unit))
        if self.case not in audit.REJECT:
            check(audit.counters(audit.load(self.path / "counters"))["populated"] == 0, "live subtree")
            save(self.path / "cleanup", [self.cleanup(), self.cleanup()])
            os.close(self.fd)
        audit.verify(self.path, self.profile, self.case)
        return elapsed


def group(profile, plan):
    neighbor = Trial(profile, "neighbor", plan["neighbor"])
    neighbor.start()
    for case in audit.CASES:
        start = now()
        before = neighbor.live()
        trial = Trial(profile, case, plan[case])
        trial.start()
        elapsed = trial.finish()
        after = neighbor.live()
        save(trial.path / "proof", dict(window=[start, now()], before=before, after=after,
                                       peak_tasks=trial.peak, stop_us=elapsed))
        print("PASS", case, flush=True)
    neighbor.finish()
    audit.streams(audit.load(neighbor.path / "journal"),
                  [audit.load(audit.BASE / plan[c] / "proof")["window"] for c in audit.CASES])
    print("PASS neighbor", flush=True)


def main(mode, manifest, *args):
    os.umask(0o077)
    audit.BASE.mkdir(mode=0o700, exist_ok=True)
    lock = os.open(audit.BASE, os.O_DIRECTORY)
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    profile = preflight(manifest)
    audit.REPORTS.mkdir(mode=0o700, exist_ok=True)
    if mode == "resume":
        resume(profile, *args)
        return
    check(mode in ("smoke", "series", "arm") and not args, "invalid mode")
    run = uuid.uuid4().hex
    profile.update(mode=mode, run=run)
    print("Run", run, flush=True)
    if mode == "arm":
        arm(profile)
        return
    plans = [{k: uuid.uuid4().hex for k in (*audit.CASES, "neighbor")} for _ in range(5 if mode == "series" else 1)]
    profile.update(rounds=plans)
    save(audit.REPORTS / run, profile)
    for plan in plans:
        group(profile, plan)
    audit.audit(run)


def arm(profile):
    # Reboot is a separate operator action. Never shut down the host from this driver.
    active, pending, completed = (uuid.uuid4().hex for _ in range(3))
    profile.update(active=active, pending=pending, completed=completed)
    run = profile["run"]
    save(audit.REPORTS / run, profile)
    done = Trial(profile, "deny", completed)
    done.start()
    done.finish()
    # Interrupt a second request between intent publication and unit submission.
    reserved = audit.BASE / pending
    prepare(reserved, profile, "deny", f"skifflet-{pending}.service")
    live = Trial(profile, "neighbor", active)
    live.start()
    save(live.path / "armed", dict(child=live.live(), completed=s1.digest(done.path / "result")))
    os.close(live.fd)
    print("Active invocation verified. Reboot the disposable guest within 60 seconds.", flush=True)


def resume(current, run):
    profile = audit.load(audit.REPORTS / audit.token(run))
    check(profile["run"] == run and profile["mode"] == "arm"
          and profile["manifest"] == current["manifest"], "wrong reboot trial")
    old, new = profile["boot"], current["boot"]
    check(old != new, "still on original boot")
    path = audit.BASE / audit.token(profile["active"])
    done = audit.BASE / audit.token(profile["completed"])
    pending = audit.BASE / audit.token(profile["pending"])
    armed = audit.load(path / "armed")
    key = audit.identity(path, profile, "neighbor")
    check(armed["child"] == audit.record(path / "created") == audit.record(path / "start")
          and audit.load(path / "instance")["child"] == armed["child"], "old creation mismatch")
    check(s1.digest(done / "result") == armed["completed"], "pre-boot result changed")
    audit.verify(done, profile, "deny")
    intent = audit.load(pending / "intent")
    check(intent["run"] == run and intent["invocation"] == pending.name and intent["boot"] == old
          and not any((pending / k).exists() for k in ("launcher", "created", "result", "instance")),
          "pending attempt has evidence")
    result = audit.record(path / "result") if (path / "result").exists() else None
    unit = f"skifflet-{path.name}.service"
    check(not (ROOT / unit).exists() and collected(unit), "unit name reused")
    if result is not None:
        check(all(result[k] == v for k, v in key.items())
              and result["writer"] == f"0::/skifflet.slice/{unit}/.control", "wrong shutdown result")
    outcome = dict(active=audit.previous_boot(old, new, result), pending=audit.previous_boot(old, new, None),
                   original_preserved=True, old_boot=old, new_boot=new)
    # Never open a pre-boot PID or call the library on a stale PID. Archive only verified
    # private metadata and preserve it for inspection. Do not recreate an old cgroup.
    runtime = path / "runtime" / path.name
    archive = path / "retired"
    source = runtime if runtime.exists() else archive
    check(not source.is_symlink() and source.is_dir(), "untrusted runtime directory")
    state = audit.load(source / "state.json")
    check(state["id"] == path.name and str(state["pid"]) == armed["child"]["pid"]
          and state["bundle"] == str(path / "bundle") and not state.get("useSystemd")
          and audit.load(source / "youki_config.json")["cgroup_path"] == f"/skifflet.slice/{unit}/workload",
          "wrong historical owner")
    if runtime.exists():
        check(not archive.exists(), "conflicting archive")
        runtime.rename(archive)
    check(not any((path / "runtime").iterdir()), "unexpected historical runtime")
    report = path / "reboot"
    if report.exists():
        check(audit.load(report) == outcome, "reboot evidence changed")
    else:
        save(report, outcome)
    print(json.dumps({k:outcome[k] for k in ("active", "pending", "original_preserved")}))


if __name__ == "__main__":
    main(*sys.argv[1:])
