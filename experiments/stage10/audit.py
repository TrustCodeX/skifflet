"""Independent read-only cross-check. Emit only aggregate counts and fixed labels."""

import csv
import hashlib
import json
import re
import sqlite3
import sys
from pathlib import Path

MODES = ("off", "online", "disconnected", "stalled")
WORK = ("setup-failure", "job-error", "checkout-a", "checkout-b", "checkout-a")
SERVICES = ("setup", "job", "checkout", "checkout", "checkout")
LENGTH = (1, 2, 3, 4, 4, 4, 5, 5, 5)
LIVE = ((), (), (2,), (2, 3), (2, 3), (3,), (3, 4), (4,), ())
SCHEMA = "skifflet.catalog.host/v1"


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def read(path):
    return json.loads(path.read_text())


def record(path):
    lines = path.read_text().splitlines()
    out = dict(x.split("=", 1) for x in lines)
    require(len(out) == len(lines), "duplicate field")
    return out


def ledger(base):
    db = sqlite3.connect((base / "ledger.db").resolve().as_uri() + "?mode=ro", uri=True)
    require(db.execute("pragma integrity_check").fetchall() == [("ok",)], "database")
    require(not db.execute("pragma foreign_key_check").fetchall(), "receipt references")
    rows = db.execute(
        "select id,name,intent,progress,resolved from attempts order by rowid"
    ).fetchall()
    runs = db.execute(
        "select id from receipts where json_extract(input,'$[0]')='run' and uid=0"
    ).fetchall()
    db.close()
    require(
        tuple(r[1] for r in rows) == WORK
        and sorted(r[0] for r in rows) == sorted(k[0] for k in runs),
        "starts",
    )
    require(
        {r[0] for r in rows}
        == {p.name for p in base.iterdir() if re.fullmatch("[0-9a-f]{32}", p.name)},
        "orphan",
    )
    identities = []
    for index, (i, name, raw, progress, resolved) in enumerate(rows):
        d = base / i
        spec, p = json.loads(raw), json.loads(progress)
        require(
            spec == read(d / "intent") and spec["id"] == i and spec["workload"] == name,
            "intent",
        )
        require(
            resolved
            and p["phase"] == "exited"
            and p["clean"]
            and not list((d / "runtime").iterdir()),
            "cleanup",
        )
        result = record(d / "result")
        expected = (
            ("killed", "KILL")
            if index == 0
            else ("exited", "42" if index == 1 else "0")
        )
        require((result["kind"], result["status"]) == expected, "exit status")
        require(
            result["writer"] == f"0::/skifflet.slice/skifflet-{i}.service/.control",
            "writer",
        )
        require(
            p["result"]["status"] == expected[1]
            and p["result"]["source"] == ("main" if index else "launcher"),
            "attribution",
        )
        require(("created" in p["events"]) == bool(index), "attachment")
        for event, body in p["events"].items():
            require(body == (d / event).read_text(), "independent record")
            fields = record(d / event)
            require(
                (fields["manager"], fields["boot"], fields["invocation"])
                == (result["manager"], spec["boot"], i),
                "identity",
            )
        if index:
            require(
                p["events"]["created"]
                == p["events"]["handoff"]
                == p["events"]["start"],
                "handoff",
            )
            require(
                record(d / "decision")["winner"] == "release"
                and record(d / "timeout")["action"] in ("passed", "completed"),
                "guard",
            )
            require(
                read(d / "verified-limits")
                == {
                    "memory.max": "67108864",
                    "pids.max": "32",
                    "cpu.max": "50000 100000",
                },
                "limits",
            )
        else:
            require(
                not any((d / f).exists() for f in ("created", "handoff", "start")),
                "false instance",
            )
        identities.append((i, spec["instance"] if index else None))
    require(len({x[1] for x in identities}) == 5, "reused instance")
    return identities


def check_view(data, step, ids):
    require(
        data["schema"] == SCHEMA
        and data["scope"] == ["example.test", "lab", "fixtures"]
        and data["source"] == "local"
        and data["traffic"] == "unobserved",
        "scope",
    )
    require(0 <= data["received_ns"] - data["observed_ns"] < 30_000_000_000, "age")
    require(
        len(data["attempts"]) == LENGTH[step]
        and len(data["instances"]) == LENGTH[step] - 1,
        "partial export",
    )
    for j, a in enumerate(data["attempts"]):
        phase = (
            "creation_failed" if not j else "running" if j in LIVE[step] else "exited"
        )
        expected_code = (42 if j == 1 else 0) if phase == "exited" else None
        require(
            a
            == {
                "service": SERVICES[j],
                "revision": "v1",
                "workload": WORK[j],
                "invocation": ids[j][0],
                "instance": ids[j][1],
                "phase": phase,
                "exit_code": expected_code,
                "liveness": "live" if j in LIVE[step] else "stopped",
                "drain": "unknown",
                "interfaces": [],
                "endpoints": [],
                "endpoint_coverage": "unknown",
            },
            "attempt mismatch or private field",
        )
    for j, p in enumerate(data["instances"], 1):
        require(
            (p["invocation"], p["instance"]) == ids[j]
            and (p["liveness"] == "live") == (j in LIVE[step]),
            "placement",
        )
        require(
            p["readiness"] == p["drain"] == p["endpoint_coverage"] == "unknown"
            and p["endpoints"] == [],
            "invented fact",
        )
    services = {r["service"]: r for r in data["services"]}
    require(
        services["setup"]["contract"] is None
        and services["job"]["contract"] == {"provides": [], "uses": []},
        "declarations",
    )


def verify(base, mode):
    ids = ledger(base)
    trace = read(base / "trace")
    require(len(trace) == 9, "checkpoint count")
    for step, row in enumerate(trace):
        states = row["state"]
        require(
            [(r["invocation"], r["instance"]) for r in states] == ids[: LENGTH[step]],
            "identity change",
        )
        require(
            tuple(j for j, r in enumerate(states) if r["phase"] == "running")
            == LIVE[step],
            "peer",
        )
        require(
            all(
                r["clean"] and r["phase"] == "exited"
                for j, r in enumerate(states)
                if j not in LIVE[step]
            ),
            "unresolved state",
        )
    delivery = [row["delivery"] for row in trace]
    n = delivery.count("accepted")
    if mode == "stalled":
        require(
            0 < n < 9 and delivery == ["accepted"] * n + ["full"] * (9 - n),
            "saturation",
        )
    else:
        require(
            delivery
            == {
                "off": ["off"] * 9,
                "online": ["accepted"] * 9,
                "disconnected": ["accepted"] * 4 + ["disconnected"] * 5,
            }[mode],
            "reader mode",
        )
    count = {"online": 9, "disconnected": 4}.get(mode, 0)
    fresh = int(mode in ("stalled", "disconnected"))
    for path, size in [("stream", count), ("fresh", fresh)]:
        file = base / (path + ".jsonl")
        entries = file.read_text().splitlines() if file.exists() else []
        require(len(entries) == size, "reader output")
        cursor = (0, 0)
        for j, line in enumerate(entries):
            view = json.loads(line)
            check_view(view, 8 if path == "fresh" else j, ids)
            next_cursor = (view["generation"], view["sequence"])
            require(view["revision"] == j + 1 and next_cursor > cursor, "cursor")
            if j == 4:
                require(next_cursor[0] > cursor[0], "controller restart")
            cursor = next_cursor
    if mode == "online":
        services, instances, edges, consumers, impact = read(base / "queries")
        require(
            next(r for r in services["services"] if r["service"] == "checkout")[
                "running"
            ]
            == 2,
            "service query",
        )
        require(
            [p["instance"] for p in instances["instances"] if p["liveness"] == "live"]
            == [ids[3][1], ids[4][1]],
            "replica query",
        )
        require(
            edges["dependencies"] == consumers["consumers"]
            and len(edges["dependencies"]) == 1,
            "edge reversal",
        )
        require(
            impact["impact"] == "unknown"
            and impact["answers"][0]["leaving"] == [ids[3][1], ids[4][1]],
            "local impact",
        )
    return [
        mode,
        9,
        5,
        4,
        n,
        count,
        delivery.count("full"),
        delivery.count("disconnected"),
        fresh,
    ]


def audit(base, expected_digest):
    data = (base / "impact.csv").read_bytes()
    require(hashlib.sha256(data).hexdigest() == expected_digest, "reference matrix")
    cases = list(csv.DictReader(data.decode().splitlines()))
    require(len(cases) == 92, "caller matrix")
    for row in cases:
        actual = read(base / (row["case"] + ".json"))
        require(
            actual["source"] == "synthetic" and actual["drain"] == [row["drain"]],
            "synthetic provenance",
        )
        ans = next(
            a
            for a in actual["answers"]
            if a["before"]["caller"]["host"] == row["caller"]
        )
        require(ans["impact"] == row["impact"], "caller assessment")
        if row["case"] == "gateway" and row["caller"] == "A":
            paths = ans["after"]["dependencies"][0]["candidates"]
            require(
                any(
                    c["identity"]["host"] == "C"
                    and "gateway drained on B" in c["reason"]
                    for c in paths
                ),
                "gateway",
            )
    return [verify(base / mode, mode) for mode in MODES]


if __name__ == "__main__":
    rows = audit(Path(sys.argv[1]), sys.argv[2])
    out = csv.writer(sys.stdout, lineterminator="\n")
    out.writerow(
        [
            "mode",
            "checkpoints",
            "attempts",
            "instances",
            "accepted",
            "read",
            "full",
            "disconnected",
            "fresh",
        ]
    )
    out.writerows(rows)
