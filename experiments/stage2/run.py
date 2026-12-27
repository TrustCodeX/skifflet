"""Bounded stage 2 experiment. Run only in the isolated reference guest."""
from contextlib import closing, contextmanager
import fcntl
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import select
import sqlite3
import subprocess
import sys
import time
import uuid


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    obj = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(obj)
    return obj


HERE = Path("/opt/skifflet-stage2")
CONTROLLER = HERE / "skifflet-stage2"
audit = module("audit", HERE / "audit.py")
s1 = module("stage1", Path("/opt/skifflet-stage1/run.py"))
# Keep the original launcher, allowed command and policy. Change only the static payload.
s1.PAYLOAD = HERE / "fixture"
check, command, save = s1.check, s1.command, s1.save


def preflight(expected):
    profile = s1.preflight()
    files = [s1.BIN, s1.PAYLOAD, s1.TEMPLATE, Path(s1.__file__), CONTROLLER, HERE / "run.py", HERE / "audit.py"]
    hashes = {str(p): s1.digest(p) for p in files}
    for path in files:
        check(not path.is_symlink() and path.stat().st_mode & 0o222 == 0, f"mutable input {path}")
    digest = hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()
    if expected == "manifest":
        print(json.dumps(hashes, indent=2))
        print(digest)
        sys.exit(0)
    check(expected == digest, "manifest mismatch")
    check(not command("systemctl", "list-units", "--all", "--no-legend",
                      "skifflet-*.service", "skifflet2-*.service"), "busy guest")
    profile["properties"] = [x if not x.startswith("RuntimeMaxSec=") else "RuntimeMaxSec=30s"
                             for x in profile["properties"]]
    return dict(profile, inputs=hashes, manifest=digest)


def wait(test, label, timeout=8):
    deadline = time.monotonic() + timeout
    while not test():
        check(time.monotonic() < deadline, f"timeout waiting for {label}")
        time.sleep(0.01)


def now():
    return time.monotonic_ns() // 1000


@contextmanager
def monitor(pid):
    fd = os.pidfd_open(int(pid))
    try:
        poll = select.poll()
        poll.register(fd, select.POLLIN)
        yield poll
    finally:
        os.close(fd)


def collected(unit):
    return not command("systemctl", "list-units", "--all", "--no-legend", unit)


def start_controller(path, name, initial):
    # Let the main process finish and reap an in-flight systemctl query on TERM.
    # The manager still enforces the stop deadline for the entire unit.
    command("systemd-run", "--quiet", "--collect", "--unit", name, "--service-type=exec",
            f"--working-directory={path}", "-p", "Restart=no", "-p", "KillMode=mixed", "-p", "RuntimeMaxSec=40s",
            "-p", "TimeoutStopSec=5s", "-p", "UMask=0077", "-p", "LimitCORE=0",
            "-p", f"ExecStopPost={CONTROLLER} post", CONTROLLER, "launch" if initial else "recover")
    fields = s1.fields(command("systemctl", "show", name, "-p",
                               "MainPID,InvocationID,ActiveState,ControlGroup,KillMode,Restart"))
    check(fields["ActiveState"] == "active" and fields["ControlGroup"] == f"/system.slice/{name}"
          and fields["KillMode"] == "mixed" and fields["Restart"] == "no", "controller policy")
    return dict(controller=fields["InvocationID"], pid=int(fields["MainPID"]))


def acknowledged(path, event):
    if not (path / "state.db").exists():
        return False
    with closing(sqlite3.connect(f"file:{path}/state.db?mode=ro", uri=True)) as db:
        return db.execute("SELECT 1 FROM observation WHERE controller=? AND pid=?",
                          (event["controller"], event["pid"])).fetchone()


def stop_controller(path, name, event):
    with monitor(event["pid"]) as controller:
        fields = s1.fields(command("systemctl", "show", name, "-p", "InvocationID,MainPID"))
        check(fields == dict(InvocationID=event["controller"], MainPID=str(event["pid"]))
              and not controller.poll(0), "wrong controller")
        if event["action"] == "kill":
            command("systemctl", "kill", "--kill-whom=main", "--signal=KILL", name)
        else:
            command("systemctl", "stop", name)
        check(controller.poll(5000), "controller survived")
        wait(lambda: collected(name), "controller collection")
        check((path / f"controller-{event['controller']}").exists(), "missing controller result")


def identity(unit, child, node, pidfd):
    pid = child["pid"]
    proc = Path("/proc") / pid
    props = s1.readback(unit, child["manager"], pid, "none", "active")
    stat = (proc / "stat").read_text().rsplit(") ", 1)[1].split()
    leaf = node / "workload"
    cgroup = (proc / "cgroup").read_text().strip()
    check(cgroup == f"0::{props['ControlGroup']}/workload" and stat[1] == "1"
          and stat[19] == child["start"] and (leaf / "cgroup.procs").read_text().split() == [pid]
          and (proc / "exe").samefile(s1.PAYLOAD) and {p.name for p in (proc / "fd").iterdir()} == set("012")
          and not pidfd.poll(0), "workload identity changed")
    return dict(pid=int(pid), start=stat[19], manager=props["InvocationID"], cgroup=cgroup[3:])


def handoff(path, unit, node, child):
    launcher = audit.read_record(path / "launcher")
    parent = int(launcher["pid"])
    manager, pid = child["manager"], int(child["pid"])
    check(launcher["manager"] == manager and child["boot"] == launcher["boot"] == s1.BOOT
          and child["invocation"] == launcher["invocation"] == path.name, "wrong launcher")
    runtime = path / "runtime" / path.name
    oci = audit.load(runtime / "state.json")
    check(oci["id"] == path.name and oci["pid"] == pid and oci["status"] == "created"
          and oci["bundle"] == str(path / "bundle") and not oci.get("useSystemd"), "OCI identity")
    check(audit.load(runtime / "youki_config.json")["cgroup_path"] == f"/skifflet.slice/{unit}/workload",
          "OCI cgroup")
    save(path / "oci", oci)
    props = s1.readback(unit, manager, parent, "main", "activating")
    observed = s1.observe(pid, child["start"], node / "workload", parent)
    save(path / "checked", dict(manager=props, child=observed))
    wait((path / "handoff").exists, "handoff")
    check(audit.read_record(path / "handoff") == child, "handoff mismatch")
    after = s1.readback(unit, manager, pid, "none", "active")
    check(s1.observe(pid, child["start"], node / "workload", parent) == observed, "process drift")
    save(path / "observed", after)
    wait(lambda: not (node / "launcher/cgroup.procs").read_text().strip(), "launcher exit")


def journal(manager, unit):
    command("journalctl", "--sync")
    messages = command("journalctl", "--no-pager", "-o", "json", "--output-fields=MESSAGE,_SYSTEMD_UNIT",
                       f"_SYSTEMD_INVOCATION_ID={manager}")
    entries = []
    for row in map(json.loads, messages.splitlines()):
        message = row.get("MESSAGE", "")
        if message.startswith("stage2 "):
            check(row["_SYSTEMD_UNIT"] == unit, "wrong journal unit")
            entries.append([int(row["__MONOTONIC_TIMESTAMP"]), message])
    return entries


def trial(profile, token, order):
    unit = f"skifflet-{token}.service"
    name = f"skifflet2-controller-{token}.service"
    node = Path("/sys/fs/cgroup/skifflet.slice") / unit
    path = audit.BASE / token
    path.mkdir(mode=0o700)
    config = s1.prepare(path, "term", token, profile)
    intent = dict(run=profile["run"], invocation=token, boot=s1.BOOT, unit=unit, service=audit.SERVICE,
                  revision="stage2-v1", workload=uuid.uuid4().hex, reserved_instance=uuid.uuid4().hex,
                  binary=profile["binary"], config=config, fixture=profile["fixture"])
    save(path / "intent", intent)
    event = start_controller(path, name, True)
    wait((path / "created").exists, "OCI create")
    child = audit.read_record(path / "created")
    manager = child["manager"]
    proof = []
    with monitor(child["pid"]) as pidfd:
        handoff(path, unit, node, child)
        for i, action in enumerate((*order, "stop")):
            if i:
                event = start_controller(path, name, False)
            wait(lambda: acknowledged(path, event), "controller observation")
            event.update(action=action, live=identity(unit, child, node, pidfd))
            time.sleep(0.10)
            stop_controller(path, name, event)
            if i < 2:
                lo = now()
                time.sleep(0.15)
                event["offline"] = identity(unit, child, node, pidfd)
                check(collected(name), "controller unexpectedly restarted")
                event["absent"] = [lo, now()]
            proof.append(event)
        save(path / "proof", proof)
        identity(unit, child, node, pidfd)
        command("systemctl", "stop", unit)
        check(pidfd.poll(5000), "workload survived stop")
    wait(lambda: collected(unit) and not node.exists(), "workload collection")
    save(path / "journal", journal(manager, unit))
    check(not (Path("/proc") / child["pid"]).exists(), "PID present or reused")
    result = audit.read_record(path / "result")
    check(result["manager"] == manager and result["invocation"] == token and result["boot"] == s1.BOOT,
          "cleanup identity")
    subprocess.run([s1.BIN, "cleanup"], cwd=path, timeout=5, check=True,
                   env={"STAGE1_ID": token, "INVOCATION_ID": manager})
    audit.verify_trial(path, profile, order)


def main(mode, manifest):
    check(mode in ("smoke", "series"), "expected smoke or series")
    os.umask(0o077)
    audit.BASE.mkdir(exist_ok=True, mode=0o700)
    lock = os.open(audit.BASE, os.O_DIRECTORY)
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    profile = preflight(manifest)
    audit.REPORTS.mkdir(exist_ok=True, mode=0o700)
    run = uuid.uuid4().hex
    trials = [uuid.uuid4().hex for _ in range(100 if mode == "series" else 1)]
    profile.update(run=run, trials=trials, mode=mode)
    save(audit.REPORTS / run, profile)
    print(f"Run {run}", flush=True)
    for i, token in enumerate(trials):
        trial(profile, token, audit.ORDERS[i % 2])
        if mode == "smoke" or (i + 1) % 10 == 0:
            print(f"PASS {i + 1}/{len(trials)}", flush=True)
    audit.audit(run)


if __name__ == "__main__":
    main(*sys.argv[1:])
