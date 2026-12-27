"""Check a complete series on the guest. No host identifiers leave the machine."""
import csv
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import sys
from contextlib import closing

BASE = Path("/var/lib/skifflet-stage1")
REPORTS = Path("/var/lib/skifflet-stage3")
# Name, controller return code, durable phase, expected runtime directory.
STEPS = [
    ("submit", 0, "pending", True),
    ("missing", 1, "unknown", True),
    ("before-commit", -9, "unknown", True),
    ("after-commit", -9, "recorded", True),
    ("before-delete", -9, "cleaning", True),
    ("after-delete", -9, "cleaning", False),
    ("recover", 0, "done", False),
    ("recover", 0, "done", False),
    ("submit", 0, "done", False),
]
CONFLICT = [("conflict", 1, "quarantined", False), ("blocked", 1, "quarantined", False)]


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def token(s):
    check(re.fullmatch("[a-f0-9]{32}", s), "malformed identifier")
    return s


def load(path):
    return json.loads(path.read_text())


def record(path):
    rows = [line.split("=", 1) for line in path.read_text().splitlines()]
    fields = dict(rows)
    check(len(rows) == len(fields), "duplicate field")
    return fields


def snapshot(path):
    with closing(sqlite3.connect(f"file:{path}/state.db?mode=ro", uri=True)) as db:
        [(state,)] = db.execute("SELECT state FROM recovery").fetchall()
        rows = db.execute("SELECT receipt,code FROM outcome").fetchall()
        check(len(rows) <= 1, "multiple results")
    return dict(state=state, result=list(rows[0]) if rows else None,
                runtime=(path / "runtime" / path.name).exists())


def trace_ok(trace, receipt, code, conflict):
    expected = STEPS + (CONFLICT if conflict else [])
    check(len(trace) == len(expected), "missing checkpoint")
    for row, (name, rc, state, runtime) in zip(trace, expected):
        result = None if state in ("pending", "unknown") else [receipt, code]
        check(row == dict(action=name, rc=rc, state=state, result=result, runtime=runtime),
              f"wrong evidence at {name}")


def verify(path, profile, code):
    uid = token(path.name)
    unit = f"skifflet-{uid}.service"
    intent = load(path / "intent")
    case = f"exit{code}"
    check(intent["invocation"] == uid and intent["unit"] == unit and intent["run"] == profile["run"]
          and intent["service"] == ["example.test", "lab", "fixtures", case]
          and intent["revision"] == "stage3-v1" and intent["boot"] == profile["boot"]
          and intent["binary"] == profile["binary"] and intent["fixture"] == profile["fixture"],
          "request mismatch")
    raw = (path / "bundle/config.json").read_bytes()
    template = raw.replace(uid.encode(), b"@ID@").replace(f'"{case}"'.encode(), b'"@MODE@"')
    check(hashlib.sha256(raw).hexdigest() == intent["config"] and
          hashlib.sha256(template).hexdigest() == profile["template"] and
          hashlib.sha256((path / "bundle/rootfs/fixture").read_bytes()).hexdigest() == intent["fixture"],
          "bundle mismatch")
    child = record(path / "created")
    manager = token(child["manager"])
    pid = child["pid"]
    before = load(path / "checked")
    after = load(path / "observed")
    oci = load(path / "oci")
    check(child == record(path / "handoff") == record(path / "start")
          and child["boot"] == intent["boot"] and child["invocation"] == uid
          and oci["id"] == uid and oci["status"] == "created" and oci["pid"] == int(pid)
          and before["manager"]["InvocationID"] == manager == after["InvocationID"]
          and before["manager"]["MainPID"] == record(path / "launcher")["pid"] != pid
          and before["child"]["start"] == child["start"] and before["child"]["ppid"] == 1
          and after["MainPID"] == pid and after["NotifyAccess"] == "none", "handoff mismatch")
    with closing(sqlite3.connect(f"file:{path}/state.db?mode=ro", uri=True)) as db:
        check(db.execute("PRAGMA integrity_check").fetchall() == [("ok",)] and
              not db.execute("PRAGMA foreign_key_check").fetchall(), "database integrity")
        [(request,)] = db.execute("SELECT intent FROM request").fetchall()
        [(instance, binding)] = db.execute("SELECT instance,binding FROM creation").fetchall()
        [(controller,)] = db.execute("SELECT controller FROM observation").fetchall()
        [(receipt, status, evidence)] = db.execute("SELECT receipt,code,evidence FROM outcome").fetchall()
    check(json.loads(request) == intent and token(instance) == intent["reserved_instance"]
          and json.loads(binding) == dict(manager=manager, pid=int(pid), start=child["start"],
                                        cgroup=f"/skifflet.slice/{unit}/workload"), "lost creation")
    check(record(path / f"controller-{token(controller)}") ==
          dict(SERVICE_RESULT="signal", EXIT_CODE="killed", EXIT_STATUS="KILL"), "controller survived")
    check(status == code and evidence == (path / "result").read_text() and record(path / "result") ==
          dict(boot=intent["boot"], invocation=uid, manager=manager, kind="exited", status=str(code),
               result="exit-code" if code else "success", writer=f"0::/skifflet.slice/{unit}/.control"),
          "wrong result or writer")
    check(sorted(load(path / "journal")) == ["stage1 err 1", "stage1 out 1"], "missing or duplicate output")
    proof = load(path / "proof")
    check(0 < proof["offline"] < proof["release"] < proof["collected"] < proof["retry"]
          and proof["hot_journal"] and proof["locked_at_exit"], "incomplete fault ordering")
    conflict = profile["mode"] == "conflict"
    trace_ok(proof["trace"], token(receipt), status, conflict)
    check(snapshot(path) == dict(state="quarantined" if conflict else "done",
                                 result=[receipt, code], runtime=False)
          and not any((path / "runtime").iterdir()) and not (path / "held").exists(), "unfinished cleanup")
    return uid, manager, controller, token(intent["workload"]), instance, receipt


def audit(run):
    profile = load(REPORTS / token(run))
    mode = profile["mode"]
    check(mode in ("series", "smoke", "conflict") and profile["run"] == run, "invalid series")
    cases = [0, 42] * (100 if mode == "series" else 1)
    trials = profile["trials"]
    check(len(trials) == len(cases), "incomplete plan")
    actual = {p.parent.name for p in BASE.glob("*/intent") if load(p)["run"] == run}
    check(actual == set(trials), "missing or extra attempt")
    seen = set()
    rows = []
    for ordinal, (uid, code) in enumerate(zip(trials, cases), 1):
        path = BASE / token(uid)
        for identity in verify(path, profile, code):
            check(identity not in seen, "duplicate identity")
            seen.add(identity)
        proof = load(path / "proof")
        rows.append((ordinal, code, proof["trace"][-1]["result"][1], proof["trace"][-1]["state"],
                     proof["collected"] - proof["release"]))
    return rows


if __name__ == "__main__":
    results = audit(sys.argv[1])
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(["trial", "expected_exit", "imported_exit", "final_state", "release_to_collection_us"])
    writer.writerows(results)
