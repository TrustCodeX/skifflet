"""Read private files in place. Export counts or an anonymized replay."""
import argparse
import csv
import json
from pathlib import Path
import re
import sqlite3
import sys

# Independent oracle. F = failed before creation, X = exited, R = observed running.
PLAN = (("before", "F"), ("job", "FX"), ("first", "FXR"), ("pair", "FXRR"),
        ("reopen", "FXRR"), ("retire", "FXXR"), ("replace", "FXXRR"),
        ("retire_peer", "FXXXR"), ("complete", "FXXXX"))
SCOPE = ["example.test", "lab", "fixtures"]
NAMES = ["before", "exit42", "idle", "idle", "idle"]
MODES = ("off", "online", "disconnected", "stalled")


def require(ok, why):
    if not ok:
        raise ValueError(why)


def read(path):
    return json.loads(path.read_text())


def fields(path):
    return dict(line.split("=", 1) for line in path.read_text().splitlines())


def records(folder, boot):
    db = sqlite3.connect((folder / "controller.db").as_uri() + "?mode=ro")
    try:
        require(db.execute("PRAGMA integrity_check").fetchall() == [("ok",)] and not
                db.execute("PRAGMA foreign_key_check").fetchall(), "damaged ledger")
        rows = db.execute("""SELECT token,intent,result,clean,instance,pid,start,manager
            FROM attempts LEFT JOIN bindings USING(token) ORDER BY attempts.rowid""").fetchall()
    finally:
        db.close()
    require(len(rows) == len(NAMES), "unexpected attempt count")
    for i, (token, raw, result, clean, instance, pid, start, manager) in enumerate(rows):
        require(re.fullmatch("[0-9a-f]{32}", token), "invalid token")
        home = Path("/var/lib/skifflet-stage1") / token
        intent = read(home / "intent")
        unit = f"skifflet-{token}.service"
        require(intent == json.loads(raw) and intent["service"] == SCOPE + [NAMES[i]] and
                intent["revision"] == ("stage1-v1" if i < 2 else "stage5-v1") and
                (intent["invocation"], intent["boot"], intent["unit"]) == (token, boot, unit), "intent")
        launch = fields(home / "launcher")
        header = dict(invocation=token, manager=launch["manager"], boot=boot)
        require(launch == dict(header, pid=launch["pid"]), "launcher")
        require(clean == 1 and not any((home / "runtime").iterdir()) and not
                (Path("/sys/fs/cgroup/skifflet.slice") / unit).exists(), "unclean unit")
        outcome = (("signal", "killed", "KILL") if not i else
                   ("exit-code", "exited", "42") if i == 1 else ("success", "exited", "0"))
        expected = dict(header, writer=f"0::/skifflet.slice/{unit}/.control",
                        result=outcome[0], kind=outcome[1], status=outcome[2])
        require(fields(home / "result") == json.loads(result) == expected, "exit evidence")
        if i == 0:
            require(instance is None and not any((home / f).exists() for f in ("created", "handoff", "start")),
                    "phantom instance")
        else:
            binding = dict(header, pid=str(pid), start=start)
            require(manager == launch["manager"] and instance == intent["reserved_instance"] and
                    all(fields(home / key) == binding for key in ("created", "handoff", "start")), "binding")
            if i >= 2:
                stop = fields(home / "stop")
                require(stop["disposition"] == "caught" and binding.items() <= stop.items(), "wrong stop")
        yield dict(service=intent["service"], revision=intent["revision"], invocation=token,
                   workload=intent["workload"], instance=instance)


def verify_frame(frame, attempts, step, sequence):
    require(frame["version"] == 1 and frame["sequence"] == sequence and
            frame["as_of_ns"] > 0, "snapshot header")
    expected = []
    for i, letter in enumerate(step):
        state = {"F": "creation_failed", "R": "running", "X": "exited"}[letter]
        code = (42 if i == 1 else 0) if letter == "X" else None
        expected.append(dict(attempts[i], state=state, exit_code=code))
    require(frame == dict(version=1, sequence=sequence, as_of_ns=frame["as_of_ns"], attempts=expected),
            "snapshot disagrees with the lifecycle")


def verify_view(frame, view):
    require(view["version"] == 1 and view["sequence"] == frame["sequence"] and
            view["as_of_ns"] == frame["as_of_ns"] and view["coverage"] == "local-trial-snapshot"
            and view["traffic"] == "unobserved", "coverage")
    contracts = {
        ("before", "stage1-v1"): None,
        ("exit42", "stage1-v1"): {"provides": [], "uses": []},
        ("idle", "stage5-v1"): {"provides": [{"name": "status", "type": "request", "protocol": "https"}],
                                "uses": []},
        ("consumer", "owner-v1"): {"provides": [], "uses": [
            {"operation": "check", "target": SCOPE + ["idle"], "interface": "status",
             "criticality": "optional", "on_unavailable": "skip_check"}]},
    }
    expected = {row["invocation"]: row for row in frame["attempts"]}
    for service in view["services"]:
        name = service["service"]
        require(name[:3] == SCOPE and service["contract"] == contracts.pop((name[3], service["revision"])),
                "declaration mismatch")
        require(service["endpoints"] == [] and service["readiness"] == service["drain"] == "unknown",
                "inferred network state")
        for row in service["attempts"]:
            require(expected.pop(row["invocation"]) == dict(row, service=name, revision=service["revision"]),
                    "identity or state drift")
    require(not contracts and not expected, "incomplete projection")


def audit(base):
    boot = read(base / "profile.json")["boot"]
    ids = set()
    report = []
    replay = []
    for mode in MODES:
        folder = base / mode
        attempts = list(records(folder, boot))
        for row in attempts:
            for key in ("invocation", "workload", "instance"):
                value = row[key]
                if value is not None:
                    require(re.fullmatch("[0-9a-f]{32}", value) and value not in ids, "identity reuse")
                    ids.add(value)
        history = read(folder / "history.json")
        require(len(history) == len(PLAN), "trace length")
        views = folder / "views.jsonl"
        observed = list(map(json.loads, views.read_text().splitlines())) if views.exists() else []
        require(len(observed) == {"off": 0, "online": 9, "disconnected": 4, "stalled": 0}[mode], "view count")
        for number, ((phase, step), row) in enumerate(zip(PLAN, history), start=1):
            frame = row["snapshot"]
            verify_frame(frame, attempts, step, number)
            seen = number <= len(observed)
            if seen:
                verify_view(frame, observed[number - 1])
            if mode != "stalled":
                require(row["offered"] == seen, "unexpected delivery")
            if mode == "online":
                replay.append(frame)
            report.append((mode, phase, len(step), len(step) - 1, step.count("R"), step.count("X"),
                           int(row["offered"]), int(seen)))
        if mode == "stalled":
            require(0 < sum(r["offered"] for r in history) < len(history), "pipe never saturated")
        if mode in ("stalled", "disconnected"):
            fresh = read(folder / "fresh.json")
            verify_frame(fresh, attempts, "FXXXX", 10)
            verify_view(fresh, read(folder / "resync.jsonl"))
            report.append((mode, "resync", 5, 4, 0, 4, 1, 1))
    # Replace all invocation, workload and Instance IDs and remove host clock information.
    for sample in replay:
        sample["as_of_ns"] = sample["sequence"]
        for n, row in enumerate(sample["attempts"], 1):
            for key, prefix in (("invocation", "a"), ("workload", "b"), ("instance", "c")):
                if row[key] is not None:
                    row[key] = prefix + f"{n:031x}"
    return report, replay


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trial", type=Path)
    parser.add_argument("--replay", action="store_true")
    args = parser.parse_args()
    report, replay = audit(args.trial.resolve())
    if args.replay:
        for sample in replay:
            print(json.dumps(sample, separators=(",", ":"), sort_keys=True))
    else:
        writer = csv.writer(sys.stdout, lineterminator="\n")
        writer.writerow(("mode", "checkpoint", "attempts", "instances", "running", "exited",
                         "pipe_accepted", "projected"))
        writer.writerows(report)
