"""Read private evidence on the guest. Export only counts from completed series."""
import csv
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import sys
from contextlib import closing

BASE = Path("/var/lib/skifflet-stage1")
REPORTS = Path("/var/lib/skifflet-stage2")
SERVICE = ["example.test", "lab", "fixtures", "numbered"]
ORDERS = (("stop", "kill"), ("kill", "stop"))


def require(condition, message):
    if not condition:
        raise ValueError(message)


def load(path):
    return json.loads(path.read_text())


def read_record(path):
    items = [line.split("=", 1) for line in path.read_text().splitlines()]
    result = dict(items)
    require(len(items) == len(result), "duplicate evidence")
    return result


def read_db(path):
    with closing(sqlite3.connect(f"file:{path}/state.db?mode=ro", uri=True)) as db:
        require(db.execute("PRAGMA integrity_check").fetchall() == [("ok",)], "damaged state")
        require(not db.execute("PRAGMA foreign_key_check").fetchall(), "broken binding")
        [(intent,)] = db.execute("SELECT intent FROM request").fetchall()
        [(instance, binding)] = db.execute("SELECT instance, binding FROM creation").fetchall()
        rows = db.execute("SELECT generation,controller,pid FROM observation ORDER BY generation").fetchall()
        return json.loads(intent), instance, json.loads(binding), rows


def sequences(entries, windows):
    """Retain journal order per stream. Never sort or deduplicate the payload."""
    counts = []
    for stream in ("out", "err"):
        prefix = f"stage2 {stream} "
        rows = [(ts, line[len(prefix):]) for ts, line in entries if line.startswith(prefix)]
        n = len(rows) - 1
        require(n > 0 and rows[-1][1] == f"end {n}", "missing tail or bad final count")
        require(all(v == str(i) for i, (_, v) in enumerate(rows[:-1], 1)), "sequence gap or replay")
        times = [ts for ts, _ in rows[:-1]]
        require(times == sorted(times), "backwards journal timestamp")
        counts.append(n)
        start = 0
        for lo, hi in windows:
            require(start < lo < hi and any(start < t < lo for t in times), "no online progress")
            require(sum(lo < t < hi for t in times) >= 5, "no sustained offline progress")
            start = hi
        require(any(t > start for t in times), "no progress after recovery")
    require(counts[0] == counts[1] and len(entries) == sum(counts) + 2, "unpaired streams")
    return counts[0]


def verify_trial(path, profile, order):
    intent, instance, live, rows = read_db(path)
    require(intent == load(path / "intent"), "intent changed")
    token = path.name
    unit = f"skifflet-{token}.service"
    require(intent["invocation"] == token and intent["unit"] == unit and intent["run"] == profile["run"]
            and intent["boot"] == profile["boot"] and intent["service"] == SERVICE
            and intent["revision"] == "stage2-v1" and intent["reserved_instance"] == instance,
            "wrong service or attempt")
    require(intent["binary"] == profile["binary"] and intent["fixture"] == profile["fixture"], "input drift")
    config = (path / "bundle/config.json").read_bytes()
    require(hashlib.sha256(config).hexdigest() == intent["config"], "changed config")
    template = config.replace(token.encode(), b"@ID@").replace(b'"term"', b'"@MODE@"')
    require(hashlib.sha256(template).hexdigest() == profile["template"], "policy drift")
    require(hashlib.sha256((path / "bundle/rootfs/fixture").read_bytes()).hexdigest() == intent["fixture"],
            "changed payload")
    child = read_record(path / "created")
    manager = child["manager"]
    pid = child["pid"]
    require(child == read_record(path / "handoff") == read_record(path / "start") and
            child["boot"] == intent["boot"] and child["invocation"] == token, "wrong release")
    require(live == dict(manager=manager, pid=int(pid), start=child["start"],
                         cgroup=f"/skifflet.slice/{unit}/workload"), "wrong binding")
    before, after = load(path / "checked"), load(path / "observed")
    require(before["manager"]["InvocationID"] == manager == after["InvocationID"]
            and before["manager"]["MainPID"] == read_record(path / "launcher")["pid"] != pid
            and after["MainPID"] == pid and after["NotifyAccess"] == "none"
            and before["child"]["start"] == child["start"] and before["child"]["ppid"] == 1
            and load(path / "oci")["pid"] == int(pid), "handoff drift")
    proof = load(path / "proof")
    windows = []
    require(len(rows) == len(proof) == 3, "missing controller generation")
    for i, ((generation, ctrl, cpid), event) in enumerate(zip(rows, proof)):
        require(re.fullmatch("[0-9a-f]{32}", ctrl) and event["controller"] == ctrl
                and event["pid"] == cpid and generation == i + 1, "wrong controller")
        require(event["live"] == live and event["action"] == (*order, "stop")[i], "wrong target")
        status = read_record(path / f"controller-{ctrl}")
        expected = ("signal", "killed", "KILL") if event["action"] == "kill" else ("success", "exited", "0")
        require(tuple(status[k] for k in ("SERVICE_RESULT", "EXIT_CODE", "EXIT_STATUS")) == expected,
                "unexpected controller termination")
        if i < 2:
            windows.append(event["absent"])
            require(event["offline"] == live, "offline process mismatch")
    result = read_record(path / "result")
    require(result == dict(boot=intent["boot"], invocation=token, manager=manager, result="success",
                           kind="exited", status="0", writer=f"0::/skifflet.slice/{unit}/.control"),
            "unexpected fixture exit")
    stop = read_record(path / "stop")
    require(stop.pop("disposition") == "caught" and int(stop.pop("wait_samples")) >= 0 and stop == child,
            "wrong stop")
    require(not any((path / "runtime").iterdir()), "runtime leak")
    count = sequences(load(path / "journal"), windows)
    return count, [manager, *(row[1] for row in rows)], instance


def audit(run):
    require(re.fullmatch("[0-9a-f]{32}", run), "invalid series ID")
    profile = load(REPORTS / run)
    trials = profile["trials"]
    require(profile["run"] == run and len(trials) == (100 if profile["mode"] == "series" else 1),
            "incomplete series")
    seen = set()
    output = []
    for i, token in enumerate(trials):
        require(re.fullmatch("[0-9a-f]{32}", token), "invalid trial ID")
        order = ORDERS[i % 2]
        count, managers, instance = verify_trial(BASE / token, profile, order)
        for key in (token, instance, *managers):
            require(key not in seen, "reused identity")
            seen.add(key)
        output.append((i + 1, *order, count, count))
    return output


if __name__ == "__main__":
    data = audit(sys.argv[1])
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(["trial", "first_loss", "second_loss", "stdout_lines", "stderr_lines"])
    writer.writerows(data)
