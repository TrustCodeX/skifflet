"""Read a stopped stage 9 ledger and evidence tree. Emit only fixed labels and counts."""

import csv
import hashlib
import json
import re
import sqlite3
import sys
from pathlib import Path

CASES = {
    "lost-commit": ("job-error",),
    "lost-reply": ("job-error",),
    "interrupt": ("job-error",),
    "storage": ("job-zero",),
    "cancel": ("checkout-c",),
    "expiry": ("checkout-c",),
    "neighbor": ("checkout-a",),
    "missing-leaf": ("missing-leaf",),
    "missing-controller": ("missing-controller",),
    "setup-failure": ("setup-failure",),
    "denied": ("denied",),
    "limit-cpu": ("limit-cpu",),
    "limit-memory": ("limit-memory",),
    "limit-pids": ("limit-pids",),
    "disabled": ("checkout-a", "checkout-b", "checkout-a"),
    "stalled": ("checkout-a", "checkout-b", "checkout-a"),
    "locked-exit": ("checkout-c",),
    "conflict": ("job-zero",),
    "reboot": ("checkout-c", "checkout-b"),
}
NO_INSTANCE = {"missing-controller", "missing-leaf", "setup-failure"}


def require(ok, what):
    if not ok:
        raise ValueError(what)


def read(path):
    return json.loads(path.read_text())


def fields(raw):
    rows = [x.split("=", 1) for x in raw.splitlines()]
    data = dict(rows)
    require(len(data) == len(rows), "duplicate field")
    return data


def sequence(lines):
    counts = []
    for channel in ("out", "err"):
        prefix = "stage2 " + channel + " "
        seq = [x[len(prefix) :] for x in lines if x.startswith(prefix)]
        n = len(seq) - 1
        require(
            n > 0 and seq == [*map(str, range(1, n + 1)), f"end {n}"],
            "stream discontinuity",
        )
        counts.append(n)
    require(counts[0] == counts[1], "different final counts")
    return counts[0]


def verify_result(case, raw, source):
    result = fields(raw)
    status = {
        "lost-commit": "42",
        "lost-reply": "42",
        "interrupt": "42",
        "missing-controller": "78",
        "missing-leaf": "78",
        "setup-failure": "KILL",
        "limit-memory": "KILL",
        "limit-pids": "KILL",
        "cancel": "KILL",
        "expiry": "KILL",
    }.get(case, "0")
    expected_source = (
        "launcher"
        if case in NO_INSTANCE
        else "init"
        if case in ("cancel", "expiry")
        else "main"
    )
    cause = (
        "timeout"
        if case in ("cancel", "expiry", "limit-pids")
        else "signal"
        if status == "KILL"
        else "success"
        if status == "0"
        else "exit-code"
    )
    kind = "killed" if status == "KILL" else "exited"
    require(
        (result["kind"], result["status"], result["result"]) == (kind, status, cause),
        "unexpected status",
    )
    require(
        source
        == {
            "source": expected_source,
            "kind": kind,
            "status": status,
            "service": cause,
            "code": int(status) if status.isdigit() else None,
        },
        "canonical result",
    )


def verify_attempt(base, case, record, old_boot, workload, instances, managers):
    spec, progress, resolved = record
    i = spec["id"]
    d = base / i
    require(
        read(d / "intent") == spec
        and spec["boot"] == old_boot
        and spec["workload"] == workload
        and spec["revision"] == "v1"
        and spec["schema"] == 1,
        "intent",
    )
    for name, label in [
        ("bundle/config.json", "config_digest"),
        ("bundle/rootfs/fixture", "fixture"),
    ]:
        require(
            hashlib.sha256((d / name).read_bytes()).hexdigest() == spec[label], "bundle"
        )
    events = progress["events"]
    for k in ("launcher", "created", "armed", "handoff", "decision", "start", "result"):
        f = d / k
        require(
            (f.read_text() if f.exists() else None) == events.get(k), "event mismatch"
        )
    manager = fields(events["launcher"])["manager"]
    require(
        manager not in managers and re.fullmatch("[0-9a-f]{32}", manager),
        "manager reuse",
    )
    managers.add(manager)
    for value in events.values():
        f = fields(value)
        require(
            (f["invocation"], f["boot"], f["manager"]) == (i, old_boot, manager),
            "attribution",
        )
    require(
        fields(events["result"])["writer"]
        == f"0::/skifflet.slice/skifflet-{i}.service/.control",
        "result writer",
    )
    verify_result(case, events["result"], progress["result"])
    bound = case not in NO_INSTANCE
    require(("created" in events) == bound, "binding")
    if bound:
        require(
            spec["instance"] not in instances and spec["instance"] != i,
            "instance reuse",
        )
        instances.add(spec["instance"])
        require(
            events["created"] == events["handoff"]
            and fields(events["armed"])["timer"] == f"s8d{i}.timer",
            "handoff",
        )
        timer = fields((d / "timeout").read_text())
        require(
            timer["invocation"] == i
            and timer["manager"] == manager
            and int(timer["check"]) >= int(fields(events["armed"])["deadline"]),
            "timer",
        )
        limits = read(d / "verified-limits")
        require(
            limits
            == {"cpu.max": "50000 100000", "pids.max": "32", "memory.max": "67108864"},
            "limits",
        )
        cancelled = case in ("cancel", "expiry")
        require(
            fields(events["decision"])["winner"]
            == ("cancel" if cancelled else "release"),
            "decision",
        )
        require(
            events.get("start") == (None if cancelled else events["created"]), "start"
        )
        if case == "expiry":
            require(timer["action"] == "stop", "independent stop")
        if case == "cancel":
            require((d / "refused").read_text() == events["created"], "cancellation")
    else:
        require(
            not {"start", "armed", "handoff", "decision"}.intersection(events),
            "unexpected release",
        )
        if case != "setup-failure":
            require(
                fields((d / "rejected").read_text())["reason"]
                == (
                    "no-pids-controller"
                    if case == "missing-controller"
                    else "missing-leaf"
                ),
                "wrong refusal",
            )
    if case.startswith("limit-"):
        k, v = {
            "limit-cpu": ("cpu.stat", "nr_throttled"),
            "limit-memory": ("memory.events.local", "oom_kill"),
            "limit-pids": ("pids.events", "max"),
        }[case]
        counters = read(d / "counters")
        require(
            int(dict(x.split() for x in counters[k].splitlines())[v]) > 0, "pressure"
        )
    if case == "conflict":
        require(
            not resolved
            and progress["phase"] == "quarantine"
            and not progress["clean"]
            and (d / "runtime" / i).exists(),
            "quarantine",
        )
        require(
            fields((d / "conflict").read_text())["status"] == "42", "conflicting report"
        )
    else:
        require(
            resolved
            and progress["phase"] == "exited"
            and progress["clean"]
            and not any((d / "runtime").iterdir()),
            "cleanup",
        )


def audit(base):
    db = sqlite3.connect((base / "ledger.db").resolve().as_uri() + "?mode=ro", uri=True)
    require(
        db.execute("pragma integrity_check").fetchall() == [("ok",)]
        and not db.execute("pragma foreign_key_check").fetchall(),
        "database",
    )
    attempts = {
        i: (json.loads(s), json.loads(p), done)
        for i, s, p, done in db.execute(
            "select id,intent,progress,resolved from attempts"
        )
    }
    require(
        set(attempts)
        == {p.name for p in base.iterdir() if re.fullmatch("[0-9a-f]{32}", p.name)},
        "orphan",
    )
    receipts = db.execute("select uid,name,key,input,id from receipts").fetchall()
    db.close()
    starts = set()
    for uid, name, key, args, i in receipts:
        cmd = json.loads(args)
        require(
            uid == 0
            and name == attempts[i][0]["workload"]
            and cmd[-2:] == ["--request", key],
            "receipt",
        )
        if cmd[0] == "run":
            require(
                cmd[:-2] == ["run", name, "--revision", "v1"] and i not in starts,
                "duplicate submission",
            )
            starts.add(i)
        else:
            require(cmd[0] in ("stop", "rm") and cmd[1] == i, "wrong mutation")
    require(starts == set(attempts), "missing receipt")
    tests = {p.name[5:]: read(p) for p in base.glob("test-*")}
    require(
        tests["protocol"] == {"denied": True, "malformed": 5}
        and tests["storage"]["denied"] == 2,
        "admission",
    )
    require(
        tests["lost-commit"]["committed"] == 0
        and tests["lost-reply"]["committed"] == 1,
        "lost reply",
    )
    old = read(base / "boot")
    require(
        tests["reboot"]["boot"] != old
        and tests["reboot"]["interrupted"]
        and tests["reboot"]["ids"] == read(base / "pending"),
        "reboot",
    )
    tests["neighbor"] = {"invocation": tests["denied"]["neighbor"]}
    require(set(tests) == set(CASES) | {"protocol"}, "case matrix")
    seen, instances, managers = set(), set(), set()
    rows = []
    for case, names in CASES.items():
        t = tests[case]
        ids = t["ids"] if "ids" in t else [t["invocation"]]
        require(len(ids) == len(names), "replica count")
        for index, (i, name) in enumerate(zip(ids, names, strict=True)):
            require(i not in seen and i == attempts[i][0]["id"], "attempt reuse")
            seen.add(i)
            verify_attempt(base, case, attempts[i], old, name, instances, managers)
            if case in ("disabled", "stalled"):
                require(
                    sequence(read(base / i / "sequence")["lines"])
                    == t["counts"][index],
                    "incorrect count",
                )
                if index < 2:
                    f = fields(attempts[i][1]["events"]["created"])
                    require(
                        t["before"][index]
                        == [
                            f["manager"],
                            f["pid"],
                            f["start"],
                            attempts[i][0]["instance"],
                        ],
                        "identity drift",
                    )
        rows.append(
            [
                case,
                len(ids),
                sum("created" in attempts[i][1]["events"] for i in ids),
                sum(attempts[i][1]["clean"] for i in ids),
                sum(t["counts"]) if case in ("disabled", "stalled") else "",
            ]
        )
    require(seen == set(attempts), "omitted trial")
    return rows


if __name__ == "__main__":
    rows = audit(Path(sys.argv[1]))
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(
        ["case", "attempts", "instances", "cleaned", "numbered_lines_per_stream"]
    )
    writer.writerows(rows)
