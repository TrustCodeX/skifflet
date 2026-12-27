#!/usr/bin/env python3
"""Cross-check one complete stage 0 series. Only fixed fields leave the guest."""
import csv
import json
from collections import Counter
from pathlib import Path
import re
import sys

RACES = ("exit0", "exit42", "before", "waiting", "ready", "after0", "after42", "stop")
ORDER = ("probe", *RACES, "term", "force") + RACES * 100
SUCCESS = ["success", "exited", "0"]
EXIT42 = ["exit-code", "exited", "42"]
KILLED = ["signal", "killed", "KILL"]
CLOSED = ["exit-code", "exited", "125"]
CANCELLED = ["exit-code", "exited", "124"]
EXPECTED = {
    "probe": [CLOSED], "exit0": [SUCCESS], "exit42": [EXIT42], "waiting": [KILLED],
    "before": [KILLED], "ready": [CLOSED], "after0": [SUCCESS], "after42": [EXIT42],
    "term": [SUCCESS], "force": [["timeout", "killed", "KILL"]], "stop": [SUCCESS, CANCELLED],
}


def require(value, reason):
    if not value:
        raise ValueError(reason)


def inspect_series(base, series):
    require(re.fullmatch("[0-9a-f]{32}", series), "invalid series")
    profile = json.loads((base / f"{series}.json").read_text())
    require(profile["mode"] == "series", "expected a full series")
    rows = [json.loads(line) for line in (base / f"{series}.jsonl").read_text().splitlines()]
    require(tuple(row["case"] for row in rows) == ORDER, "missing or out-of-order cases")
    managers, reservations = set(), set()
    actual = Counter()
    for path in base.glob("*/intent"):
        intent = json.loads(path.read_text())
        if intent["run"] != series:
            continue
        directory = path.parent
        token = directory.name
        case = intent["case"]
        unit = f"skifflet-{token}.service"
        require(intent["invocation"] == token and intent["unit"] == unit, "wrong invocation")
        require(intent["binary"] == profile["binary"] and intent["boot"] == profile["boot"], "drift")
        reservations.add(intent["reserved_instance"])
        created = case != "before"
        transferred = created and case != "waiting"
        started = transferred and case not in ("ready", "probe")
        names = {"root", "launcher", "intent", "result", "verified"}
        if created:
            names.update(["created", "checked"])
        if transferred:
            names.update(["handoff", "observed"])
        if started:
            names.add("start")
        require(names == {p.name for p in directory.iterdir()}, "unexpected evidence set")

        def record(key):
            data = dict(line.split("=", 1) for line in (directory / key).read_text().splitlines())
            require(data["boot"] == profile["boot"] and data["invocation"] == token, "wrong boot or attempt")
            return data

        launcher = record("launcher")
        manager = launcher["manager"]
        managers.add(manager)
        if created:
            child = record("created")
            checked = json.loads((directory / "checked").read_text())
            observed = checked["child"]
            require(child["manager"] == manager == checked["manager"]["InvocationID"], "wrong manager")
            require(checked["manager"]["MainPID"] == launcher["pid"] != child["pid"], "wrong launcher")
            require(observed["ppid"] == 1 and str(observed["pid"]) == child["pid"]
                    and observed["start"] == child["start"], "wrong process")
        if transferred:
            after = json.loads((directory / "observed").read_text())
            require(after["MainPID"] == child["pid"] and after["InvocationID"] == manager
                    and after["NotifyAccess"] == "none" and record("handoff") == child, "wrong handoff")
        if started:
            require(record("start") == child, "different release target")
        result = record("result")
        require(result["manager"] == manager, "wrong result")
        require(result["writer"] == f"0::/skifflet.slice/{unit}/.control", "unexpected writer")
        status = [result["result"], result["kind"], result["status"]]
        require(status in EXPECTED[case], "unexpected outcome")
        streams = 2 if started and status != CANCELLED else 0
        verified = dict(case=case, result=status, streams=streams, collected=True)
        require(json.loads((directory / "verified").read_text()) == verified, "trial mismatch")
        actual[json.dumps(verified, sort_keys=True)] += 1
    require(len(managers) == len(reservations) == len(rows), "duplicate identity or incomplete evidence")
    require(actual == Counter(json.dumps(row, sort_keys=True) for row in rows), "summary mismatch")
    return rows


def export(rows, stream):
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(["ordinal", "case", "service_result", "exit_kind", "exit_status", "stream_markers"])
    for index, row in enumerate(rows, 1):
        writer.writerow([index, row["case"], *row["result"], row["streams"]])


if __name__ == "__main__":
    export(inspect_series(Path("/var/lib/skifflet-stage0"), sys.argv[1]), sys.stdout)
