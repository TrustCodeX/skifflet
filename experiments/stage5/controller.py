"""One resident experiment controller, a local SQLite writer and private test FIFOs."""
import fcntl
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import uuid

sys.path.insert(0, "/opt/s5")
from common import (CG, DB, boot, check, cmd, digest, original as s, wait)

REQUEST, REPLY = DB / "request", DB / "reply"
PROFILE = {"fixture": digest(s.PAYLOAD), "template": digest(s.TEMPLATE)}
UNIT = "s5-controller.service"


def unit(token):
    check(re.fullmatch("[a-f0-9]{32}", token), "invalid token")
    return f"skifflet-{token}.service"


def evidence(token, key):
    row = s.fields((s.BASE / token / key).read_text())
    check(row["boot"] == boot and row["invocation"] == token, "wrong invocation")
    return row


def launch(db, token):
    path = s.BASE / token
    name = unit(token)
    node = CG / "skifflet.slice" / name
    check(digest(path / "bundle/config.json") == s_hash(token), "unexpected bundle")
    intent = dict(invocation=token, boot=boot, unit=name, service=["example.test", "lab", "fixtures", "idle"],
                  revision="stage5-v1", workload=uuid.uuid4().hex, reserved_instance=uuid.uuid4().hex,
                  fixture=PROFILE["fixture"], config=s_hash(token))
    s.save(path / "intent", intent)
    with db:
        db.execute("INSERT INTO attempts(token,intent) VALUES (?,?)", (token, json.dumps(intent)))
    args = ["systemd-run", "--no-block", "--quiet", "--unit", name, "--slice=skifflet.slice",
            f"--working-directory={path}", "-E", f"STAGE1_ID={token}", "-E", "STAGE1_CASE=term",
            "-E", f"STAGE1_FIXTURE={PROFILE['fixture']}", "-p", f"ReadWritePaths={node}"]
    for prop in s.PROPERTIES:
        args.extend(["-p", "RuntimeMaxSec=305s" if prop.startswith("RuntimeMaxSec=") else prop])
    cmd(*args, s.BIN)
    wait((path / "created").exists, "create")
    launch_info = evidence(token, "launcher")
    child = evidence(token, "created")
    pid, launcher = int(child["pid"]), int(launch_info["pid"])
    manager = launch_info["manager"]
    state = json.loads((path / "runtime" / token / "state.json").read_text())
    check(child["manager"] == manager and state["id"] == token and state["pid"] == pid
          and state["status"] == "created" and not state.get("useSystemd"), "OCI evidence")
    fd = os.pidfd_open(pid)
    try:
        before = s.readback(name, manager, launcher, "main", "activating")
        obs = s.observe(pid, child["start"], node / "workload", launcher)
        s.save(path / "checked", dict(manager=before, child=obs))
        wait((path / "handoff").exists, "handoff")
        check(child == evidence(token, "handoff"), "handoff identity")
        after = s.readback(name, manager, pid, "none", "active")
        check(s.observe(pid, child["start"], node / "workload", launcher) == obs, "handoff drift")
        s.save(path / "observed", after)
        wait(lambda: not (node / "launcher/cgroup.procs").read_text().strip(), "launcher exit")
        check(child == evidence(token, "start"), "wrong start evidence")

        def executed():
            # Launcher exit and workload exec are ordered independently.
            check(f"Pid:\t{pid}\n" in Path(f"/proc/self/fdinfo/{fd}").read_text(), "lost process")
            return Path(f"/proc/{pid}/exe").samefile(s.PAYLOAD)

        wait(executed, "original fixture exec", seconds=4)
        check(executed(), "lost executable")
        s.readback(name, manager, pid, "none", "active")
        with db:
            db.execute("INSERT INTO bindings VALUES (?,?,?,?,?)",
                       (token, intent["reserved_instance"], pid, child["start"], manager))
    finally:
        os.close(fd)
    return [pid, manager, intent["reserved_instance"]]


def s_hash(token):
    import hashlib
    text = s.TEMPLATE.read_text().replace("@MODE@", "term").replace("@ID@", token)
    return hashlib.sha256(text.encode()).hexdigest()


def recover(db):
    rows = db.execute("""SELECT token,intent,instance,pid,start,manager FROM attempts
                         LEFT JOIN bindings USING(token) WHERE result IS NULL""").fetchall()
    units = set(cmd("systemctl", "list-units", "--plain", "--no-legend", "--all",
                    "skifflet-*.service").splitlines())
    check({line.split()[0] for line in units} == {unit(row[0]) for row in rows}, "unit set changed")
    current = {}
    if rows:
        data = cmd("systemctl", "show", "-p", "Id,MainPID,InvocationID,ActiveState",
                   *(unit(row[0]) for row in rows))
        current = {p["Id"]: p for p in map(s.fields, data.split("\n\n"))}
    attached = {}
    for token, intent, instance, pid, start, manager in rows:
        name = unit(token)
        check(json.loads(intent) == json.loads((s.BASE / token / "intent").read_text())
              and instance == json.loads(intent)["reserved_instance"], "lost binding")
        check(current[name] == dict(Id=name, MainPID=str(pid), InvocationID=manager, ActiveState="active"),
              "manager mismatch")
        record = evidence(token, "start")
        check(record == evidence(token, "handoff") == evidence(token, "created")
              and record["manager"] == manager and record["pid"] == str(pid)
              and record["start"] == start, "wrong execution")
        proc = Path(f"/proc/{pid}")
        fields = (proc / "stat").read_text().rsplit(") ", 1)[1].split()
        check(fields[1] == "1" and fields[19] == start and (proc / "exe").samefile(s.PAYLOAD)
              and (proc / "cgroup").read_text().strip() == f"0::/skifflet.slice/{name}/workload", "stale PID")
        attached[token] = [pid, manager, instance]
    return attached


def stop(db, token, binding):
    path, name = s.BASE / token, unit(token)
    pid, manager, _ = binding
    s.readback(name, manager, pid, "none", "active")
    cmd("systemctl", "stop", name)
    wait(lambda: not (CG / "skifflet.slice" / name).exists() and not cmd(
        "systemctl", "list-units", "--all", "--plain", "--no-legend", name), "collection")
    result = evidence(token, "result")
    check(result["manager"] == manager and result["writer"] == f"0::/skifflet.slice/{name}/.control",
          "wrong writer")
    s.validate("term", tuple(result[k] for k in ("result", "kind", "status")))
    check(evidence(token, "stop")["disposition"] == "caught", "stop not handled")
    with db:
        check(db.execute("UPDATE attempts SET result=? WHERE token=? AND result IS NULL",
                         (json.dumps(result), token)).rowcount == 1, "duplicate result")
    subprocess.run([s.BIN, "cleanup"], check=True, timeout=5, cwd=path,
                   env={"STAGE1_ID": token, "INVOCATION_ID": manager})
    check(not any((path / "runtime").iterdir()), "runtime remains")
    with db:
        db.execute("UPDATE attempts SET clean=1 WHERE token=?", (token,))


def serve():
    os.umask(0o077)
    lock = os.open(DB, os.O_DIRECTORY)
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    db = sqlite3.connect(DB / "controller.db")
    db.executescript("""
        PRAGMA foreign_keys=ON;
        PRAGMA journal_mode=DELETE;
        PRAGMA synchronous=EXTRA;
        CREATE TABLE IF NOT EXISTS attempts(token TEXT PRIMARY KEY, intent TEXT NOT NULL,
            result TEXT, clean INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS bindings(token TEXT PRIMARY KEY REFERENCES attempts,
            instance TEXT UNIQUE, pid INTEGER, start TEXT, manager TEXT UNIQUE);
    """)
    for name, expected in (("foreign_keys", 1), ("journal_mode", "delete"), ("synchronous", 3)):
        check(db.execute("PRAGMA " + name).fetchone()[0] == expected, name)
    check(not db.execute("SELECT 1 FROM attempts WHERE result IS NOT NULL AND clean=0").fetchone(),
          "pending cleanup")
    active = recover(db)
    with REQUEST.open() as commands, REPLY.open("w") as replies:
        print(json.dumps(active), file=replies, flush=True)
        for line in commands:
            action, token = line.split()
            unit(token)
            if action == "launch":
                check(len(active) < 100 and token not in active, "invalid launch")
                active[token] = reply = launch(db, token)
            else:
                check(action == "stop" and token in active, "invalid stop")
                stop(db, token, active[token])
                reply = active.pop(token)
            print(json.dumps(reply), file=replies, flush=True)


if __name__ == "__main__":
    serve()
