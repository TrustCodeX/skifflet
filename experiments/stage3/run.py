"""Disposable guest only. Kill the controller before OCI release and across recovery boundaries."""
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


HERE = Path("/opt/skifflet-stage3")
CONTROLLER = HERE / "skifflet-stage3"
POST = Path("/opt/skifflet-stage2/skifflet-stage2")
audit = module("audit", HERE / "audit.py")
s1 = module("stage1", Path("/opt/skifflet-stage1/run.py"))
check, save, command = audit.check, s1.save, s1.command


def preflight(expected):
    profile = s1.preflight()
    files = [s1.BIN, s1.PAYLOAD, s1.TEMPLATE, Path(s1.__file__), POST, CONTROLLER, HERE / "run.py", HERE / "audit.py"]
    hashes = {str(p): s1.digest(p) for p in files}
    for path in files:
        for p in (path, *path.parents):
            st = p.lstat()
            check(not p.is_symlink() and st.st_uid == 0 and not st.st_mode & 0o022, "unsafe input")
        check(not path.stat().st_mode & 0o222, "mutable input")
    digest = hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()
    if expected == "manifest":
        print(json.dumps(hashes, indent=2))
        print(digest)
        sys.exit(0)
    check(digest == expected, "manifest mismatch")
    check(collected("skifflet*.service"), "busy guest")
    profile["properties"] = [x if not x.startswith("RuntimeMaxSec=") else "RuntimeMaxSec=30s"
                             for x in profile["properties"]]
    return dict(profile, inputs=hashes, manifest=digest)


def collected(unit):
    return not command("systemctl", "list-units", "--all", "--no-legend", unit)


def wait(test, label):
    deadline = time.monotonic() + 10
    while not test():
        check(time.monotonic() < deadline, f"timeout waiting for {label}")
        time.sleep(0.005)


def now():
    return time.monotonic_ns() // 1000


def release(path, unit, node, name, child):
    launcher = audit.record(path / "launcher")
    parent = int(launcher["pid"])
    pid = int(child["pid"])
    manager = child["manager"]
    check(launcher["manager"] == manager and launcher["boot"] == child["boot"] == s1.BOOT
          and launcher["invocation"] == child["invocation"] == path.name, "launcher identity")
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
    wait(lambda: collected(name), "controller collection")
    offline = now()
    [post] = path.glob("controller-*")
    check(audit.record(post) == dict(SERVICE_RESULT="signal", EXIT_CODE="killed", EXIT_STATUS="KILL"),
          "missing controller crash")
    check(audit.record(path / "handoff") == child and not (path / "start").exists(), "release order")
    after = s1.readback(unit, manager, pid, "none", "active")
    check(s1.observe(pid, child["start"], node / "workload", parent) == observed, "process drift")
    with closing(sqlite3.connect(f"file:{path}/state.db?mode=rw", uri=True)) as db:
        db.execute("BEGIN EXCLUSIVE")
        check(db.execute("SELECT count(*) FROM outcome").fetchone() == (0,), "premature result")
        released = now()
        save(path / "observed", after)
        wait(lambda: (path / "result").exists() and not node.exists() and collected(unit), "result and collection")
        check(db.in_transaction and collected(name) and db.execute("SELECT count(*) FROM outcome").fetchone() == (0,),
              "writer depended on controller")
        end = now()
        db.rollback()
    return dict(offline=offline, release=released, collected=end, locked_at_exit=True)


@contextmanager
def withhold(path):
    # Retain the genuine immutable record under another name throughout the injection.
    original, held = path / "result", path / "held"
    check(not held.exists(), "unexpected evidence")
    original.rename(held)
    try:
        yield
    finally:
        if original.exists():
            check(not (path / "injected").exists(), "unexpected injected record")
            original.rename(path / "injected")
        held.rename(original)


def replay(path, proof, code, conflict):
    trace = []
    proof["retry"] = now()

    def invoke(action):
        mode = "recover" if action in ("missing", "conflict", "blocked") else action
        run = subprocess.run([CONTROLLER, mode], cwd=path, capture_output=True, text=True, timeout=10)
        if mode == "submit":
            check(run.returncode == 0 and run.stdout.strip() == path.name, "retry mismatch")
        elif action in ("missing", "conflict", "blocked"):
            reason = "unknown" if action == "missing" else "quarantined"
            check(run.returncode == 1 and f"recovery blocked: {reason}" in run.stderr, "unsafe recovery")
        elif mode == "recover":
            check(run.returncode == 0, run.stderr)
        else:
            check(run.returncode == -9, f"missed crash at {action}: {run.stderr}")
        if mode == "before-commit":
            proof["hot_journal"] = (path / "state.db-journal").stat().st_size > 0
            # Reopen through the controller so SQLite can roll back before a read-only audit.
            retry = subprocess.run([CONTROLLER, "submit"], cwd=path, text=True, capture_output=True, timeout=10)
            check(retry.returncode == 0 and retry.stdout.strip() == path.name, "rollback retry")
        trace.append(dict(action=action, rc=run.returncode, **audit.snapshot(path)))
        return run.stdout.strip()

    # All retries operate on the original request directory.
    invoke("submit")
    with withhold(path):
        invoke("missing")
    for step in ("before-commit", "after-commit", "before-delete", "after-delete"):
        invoke(step)
    first = invoke("recover")
    check(invoke("recover") == first, "reply changed on replay")
    invoke("submit")
    check(first.split() == [path.name, audit.load(path / "intent")["reserved_instance"],
                            trace[-1]["result"][0], str(code)], "lost result")
    if conflict:
        with withhold(path):
            old = (path / "held").read_text()
            wrong = old.replace(f"status={code}\n", "status=7\n").replace("result=success", "result=exit-code")
            with (path / "result").open("x") as f:
                f.write(wrong)
            invoke("conflict")
        invoke("blocked")
    proof["trace"] = trace
    save(path / "proof", proof)


def trial(profile, uid, code):
    unit = f"skifflet-{uid}.service"
    name = f"skifflet3-controller-{uid}.service"
    node = Path("/sys/fs/cgroup/skifflet.slice") / unit
    path = audit.BASE / uid
    path.mkdir(mode=0o700)
    case = f"exit{code}"
    config = s1.prepare(path, case, uid, profile)
    save(path / "intent", dict(run=profile["run"], invocation=uid, boot=s1.BOOT, unit=unit,
         service=["example.test", "lab", "fixtures", case], revision="stage3-v1",
         workload=uuid.uuid4().hex, reserved_instance=uuid.uuid4().hex,
         binary=profile["binary"], config=config, fixture=profile["fixture"]))
    command("systemd-run", "--quiet", "--collect", "--unit", name, "--service-type=exec",
            f"--working-directory={path}", "-p", "Restart=no", "-p", "KillMode=mixed",
            "-p", "RuntimeMaxSec=40s", "-p", "TimeoutStopSec=5s", "-p", "UMask=0077",
            "-p", "LimitCORE=0", "-p", f"ExecStopPost={POST} post", CONTROLLER, "submit")
    wait((path / "created").exists, "creation")
    child = audit.record(path / "created")
    pidfd = os.pidfd_open(int(child["pid"]))
    try:
        poll = select.poll()
        poll.register(pidfd, select.POLLIN)
        proof = release(path, unit, node, name, child)
        check(poll.poll(0), "original init survived collection")
    finally:
        os.close(pidfd)
    check(not (Path("/proc") / child["pid"]).exists(), "PID present or reused")
    command("journalctl", "--sync")
    messages = command("journalctl", "--no-pager", "-o", "cat", f"_SYSTEMD_INVOCATION_ID={child['manager']}",
                       f"_SYSTEMD_UNIT={unit}")
    save(path / "journal", [line for line in messages.splitlines() if line.startswith("stage1 ")])
    replay(path, proof, code, profile["mode"] == "conflict")
    audit.verify(path, profile, code)


def main(mode, manifest):
    check(mode in ("smoke", "series", "conflict"), "invalid mode")
    os.umask(0o077)
    audit.BASE.mkdir(mode=0o700, exist_ok=True)
    lock = os.open(audit.BASE, os.O_DIRECTORY)
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    profile = preflight(manifest)
    audit.REPORTS.mkdir(mode=0o700, exist_ok=True)
    run = uuid.uuid4().hex
    cases = [0, 42] * (100 if mode == "series" else 1)
    trials = [uuid.uuid4().hex for _ in cases]
    profile.update(run=run, trials=trials, mode=mode)
    save(audit.REPORTS / run, profile)
    print("Run", run, flush=True)
    for i, (uid, code) in enumerate(zip(trials, cases), 1):
        trial(profile, uid, code)
        if i % 20 == 0 or i == len(trials):
            print(f"PASS {i}/{len(trials)}", flush=True)
    audit.audit(run)


if __name__ == "__main__":
    main(*sys.argv[1:])
