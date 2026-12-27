#!/usr/bin/env python3
"""Audit private OCI evidence locally and export only enumerated public fields."""
import csv
import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path

RACES = ("exit0", "exit42", "before", "waiting", "ready", "after0", "after42", "stop")
ORDER = ("probe", *RACES, "term", "force") + RACES * 100
KILL = ["signal", "killed", "KILL"]
TIMEOUT = ["timeout", "killed", "KILL"]
OK = ["success", "exited", "0"]
JOB = ["exit-code", "exited", "42"]
EXPECTED = dict(probe=KILL, before=KILL, waiting=KILL, ready=TIMEOUT,
                exit0=OK, exit42=JOB, after0=OK, after42=JOB, stop=OK, term=OK, force=TIMEOUT)


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def load(path):
    return json.loads(path.read_text())


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inspect_trial(path, intent, profile):
    token = path.name
    unit = f"skifflet-{token}.service"
    case = intent["case"]
    created = case != "before"
    handed = created and case != "waiting"
    started = handed and case not in ("probe", "ready")
    names = {"bundle", "runtime", "intent", "launcher", "result", "verified"}
    if created:
        names.update(["oci", "created", "checked"])
    if handed:
        names.update(["handoff", "observed"])
    if started:
        names.add("start")
    boundary = {"stop": "caught", "term": "caught", "force": "ignored", "ready": "deadline"}.get(case)
    if boundary:
        names.add("stop")
    require(names == {p.name for p in path.iterdir()}, "wrong evidence set")
    require(not any((path / "runtime").iterdir()), "runtime state remains")
    require(intent["invocation"] == token and intent["unit"] == unit, "wrong invocation")
    require(intent["binary"] == profile["binary"] and intent["boot"] == profile["boot"], "drift")
    bundle = path / "bundle"
    config = bundle / "config.json"
    require(sha(config) == intent["config"], "config changed")
    require(sha(bundle / "rootfs/fixture") == intent["fixture"] == profile["fixture"], "payload changed")
    spec = load(config)
    mode = dict(exit0="exit0", after0="exit0", exit42="exit42", after42="exit42",
                force="force").get(case, "term")
    require(spec["process"]["args"] == ["/fixture", mode], "wrong command")
    require(spec["linux"]["cgroupsPath"] == f"/skifflet.slice/{unit}/workload", "wrong cgroup")
    template = config.read_text().replace(token, "@ID@").replace(f'"{mode}"', '"@MODE@"')
    require(hashlib.sha256(template.encode()).hexdigest() == profile["template"], "policy mismatch")

    def record(name):
        value = dict(line.split("=", 1) for line in (path / name).read_text().splitlines())
        require(value["boot"] == profile["boot"] and value["invocation"] == token, "wrong boot or attempt")
        return value

    launcher = record("launcher")
    manager = launcher["manager"]
    if created:
        child = record("created")
        oci = load(path / "oci")
        require(oci["id"] == token and oci["status"] == "created" and oci["useSystemd"] is False
                and oci["bundle"] == str(bundle) and str(oci["pid"]) == child["pid"], "OCI state")
        checked = load(path / "checked")
        before, observed = checked["manager"], checked["child"]
        require(child["manager"] == manager == before["InvocationID"], "manager drift")
        require(before["MainPID"] == launcher["pid"] != child["pid"], "wrong launcher")
        require(observed["ppid"] == 1 and observed["pid"] == oci["pid"]
                and observed["start"] == child["start"], "wrong process")
    if handed:
        after = load(path / "observed")
        require(after["MainPID"] == child["pid"] and after["InvocationID"] == manager
                and after["NotifyAccess"] == "none" and record("handoff") == child, "wrong handoff")
    if started:
        require(record("start") == child, "wrong start target")
    if boundary:
        stop = record("stop")
        require(stop.pop("disposition") == boundary, "wrong stop disposition")
        minimum = 1 if profile.get("mode") == "overlap" else 0
        require(int(stop.pop("wait_samples")) >= minimum and stop == child, "wrong stop target")
    result = record("result")
    require(result["manager"] == manager, "wrong result")
    require(result["writer"] == f"0::/skifflet.slice/{unit}/.control", "unexpected writer")
    status = [result[k] for k in ("result", "kind", "status")]
    require(status == EXPECTED[case], "unexpected exit")
    verified = dict(case=case, result=status, streams=2 if started else 0, collected=True, cleaned=True)
    require(load(path / "verified") == verified, "trial mismatch")
    return manager, verified


def inspect_series(base, series):
    require(re.fullmatch("[0-9a-f]{32}", series), "invalid series")
    profile = load(base / f"{series}.json")
    require(profile["mode"] in ("series", "overlap"), "expected a full series")
    expected_order = ORDER if profile["mode"] == "series" else ("stop",) * 100
    rows = [json.loads(line) for line in (base / f"{series}.jsonl").read_text().splitlines()]
    require(tuple(row["case"] for row in rows) == expected_order, "missing or out-of-order cases")
    managers, reservations = set(), set()
    actual = Counter()
    for path in base.glob("*/intent"):
        intent = load(path)
        if intent["run"] == series:
            manager, entry = inspect_trial(path.parent, intent, profile)
            managers.add(manager)
            reservations.add(intent["reserved_instance"])
            actual[json.dumps(entry, sort_keys=True)] += 1
    require(len(managers) == len(reservations) == len(rows), "missing or repeated identity")
    require(actual == Counter(json.dumps(row, sort_keys=True) for row in rows), "summary mismatch")
    return rows


def export(rows, stream):
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(["ordinal", "case", "service_result", "exit_kind", "exit_status", "stream_markers"])
    for index, row in enumerate(rows, 1):
        writer.writerow([index, row["case"], *row["result"], row["streams"]])


if __name__ == "__main__":
    export(inspect_series(Path("/var/lib/skifflet-stage1"), sys.argv[1]), sys.stdout)
