"""Validate paired guest observations offline. Do not infer a paid launch verdict."""

import itertools
import json
import math
import sys
from datetime import datetime
from pathlib import Path

CASES = ("cpu", "tasks", "blocks", "inodes", "io", "memory")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def count(n):
    return type(n) is int and n > 0


def check_pressure(case, event):
    require(
        event["limited"] is True and 124 < event["elapsed"] < 160, "no sustained case"
    )
    if case in ("tasks", "memory", "cpu"):
        require(count(event["tasks"]) and event["tasks"] <= 32, "invalid task count")
        require(
            count(event["memory"]) and event["memory"] <= 64 << 20, "invalid memory use"
        )
        expected = {"cpu": "busy", "tasks": "capped", "memory": "oom"}[case]
        require(
            count(event["events"]) and event["response"] == expected,
            "missing kernel limit event",
        )
        if case == "tasks":
            require(event["tasks"] == 32, "task ceiling not reached")
        if case == "memory":
            require(event["memory"] >= 48 << 20, "insufficient memory pressure")
    elif case in ("blocks", "inodes"):
        depleted, remaining = (
            ("blocks", "inodes") if case == "blocks" else ("inodes", "blocks")
        )
        require(
            event["errno"] == 28
            and type(event[depleted]) is int
            and event[depleted] == 0
            and count(event[remaining]),
            "wrong exhausted resource",
        )
    else:
        require(
            event["configured"] is True and 126 <= event["seconds"] < 147, "I/O window"
        )
        require(
            count(event["written"])
            and event["written"] % (4 << 20) == 0
            and event["written"] <= 34 * (4 << 20),
            "invalid ring writes",
        )
        rate = event["written"] / event["seconds"]
        require(0 < rate <= 1_050_000, "I/O ceiling")


def check_neighbor(event):
    values = event["latencies"]
    expected = 135 if event["case"].endswith("-memory") else 121
    require(
        isinstance(values, list) and event["samples"] == len(values) == expected,
        "incomplete sample window",
    )
    require(expected - 1 <= event["elapsed"] < expected + 7, "neighbor duration")
    require(
        all(type(x) in (int, float) and 0 <= x < 5000 for x in values),
        "invalid latency",
    )
    require(max(values) == event["maximum_ms"], "inconsistent maximum")
    return values


def summarize(events):
    checks = set()
    pairs = {}
    for event in events:
        side, kind = event["side"], event["kind"]
        require(side in ("a", "b"), "unknown guest")
        if kind == "isolation":
            label = (side, event["role"])
            require(
                event["role"] in ("diagnostic", "static")
                and label not in checks
                and event["controls"] is True,
                "missing or duplicate control",
            )
            checks.add(label)
            continue
        hot, case = event["case"].split("-")
        require(hot in ("a", "b") and case in CASES, "unknown case")
        require(kind == ("pressure" if hot == side else "neighbor"), "wrong observer")
        pair = pairs.setdefault(event["case"], {})
        require(kind not in pair, "duplicate observation")
        pair[kind] = event
    require(len(checks) == 4 and len(pairs) == 12, "missing scope or case")
    totals = []
    cases = []
    for key, pair in sorted(pairs.items()):
        require(set(pair) == {"neighbor", "pressure"}, "unpaired evidence")
        hot = pair["pressure"]
        cold = pair["neighbor"]
        check_pressure(key.split("-")[1], hot)
        totals.extend(check_neighbor(cold))
        cases.append(
            {"case": key, "samples": cold["samples"], "max_ms": cold["maximum_ms"]}
        )
    totals.sort()
    return {
        "cases": cases,
        "samples": len(totals),
        "max_ms": max(totals),
        "p99_ms": totals[math.ceil(0.99 * len(totals)) - 1],
        "paid_launch": "blocked",
    }


def read(log, side):
    lines = Path(log).read_text(errors="replace").splitlines()
    require(
        lines.count("S84-complete") == 1
        and not any("S84-ABORT" in x for x in lines)
        and not any(
            x.startswith("S84-json ") for x in lines[lines.index("S84-complete") + 1 :]
        ),
        "incomplete boot",
    )
    for line in lines:
        if line.startswith("S84-json "):
            event = json.loads(line.removeprefix("S84-json "))
            require(event["side"] == side, "wrong log")
            yield event


def reserve(lines):
    """Check the observer's UTC samples, including a possible midnight rollover."""
    times = []
    memory = []
    for line in lines:
        if line.startswith('Waiting for VM "') or (
            line.startswith('VM "') and line.endswith("has been successfully started.")
        ):
            continue
        clock, unit, value = line.split()
        require(unit == "free", "unexpected guard record")
        stamp = datetime.strptime(clock, "%H:%M:%S")
        second = 3600 * stamp.hour + 60 * stamp.minute + stamp.second
        times.append(second)
        memory.append(int(value))
    gaps = [(end - start) % 86400 for start, end in itertools.pairwise(times)]
    require(len(times) >= 2 and 12 * 120 <= sum(gaps) <= 39 * 60, "guard duration")
    require(max(gaps) <= 5, "monitor gap")
    require(memory[0] >= 5400 and min(memory) >= 3200, "reserve")
    return {
        "samples": len(times),
        "seconds": sum(gaps),
        "largest_gap_s": max(gaps),
        "minimum_mib": min(memory),
    }


def main(args):
    if len(args) == 2 and args[0] == "--replay":
        lines = Path(args[1]).read_text().splitlines()
        return {"public_events_only": summarize(map(json.loads, lines))}
    if len(args) != 3:
        sys.exit("usage: audit.py A.log B.log guard.log | --replay observations.jsonl")
    result = summarize([*read(args[0], "a"), *read(args[1], "b")])
    result["parent"] = reserve(Path(args[2]).read_text().splitlines())
    return result


if __name__ == "__main__":
    try:
        print(json.dumps(main(sys.argv[1:]), indent=2))
    except (KeyError, OSError, TypeError, ValueError):
        sys.exit("BLOCKED: missing or inconsistent observations")
