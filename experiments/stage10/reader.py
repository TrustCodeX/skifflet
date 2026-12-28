"""Read-only local projection and explicitly selected synthetic impact views."""

import argparse
import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
# In the guest the reviewed Python files share a root-owned installation directory.
sys.path.insert(0, str(HERE))
if not (HERE / "reports.py").is_file():
    sys.path.extend([str(HERE.parent / "stage7"), str(HERE.parent / "stage6")])

import catalog as legacy
import replay
import scenarios

from receiver import SCHEMA, Frame, Identity, Receiver, Replica, Synthetic

LOCAL = legacy.SCOPE
LOCAL_HOST = "local"
CONTRACTS = {
    ("job", "v1"): {"provides": [], "uses": []},
    ("checkout", "v1"): {"provides": ["status"], "uses": []},
    ("consumer", "v1"): {
        "provides": [],
        "uses": [
            {
                "operation": "check",
                "provider": "checkout",
                "interface": "status",
                "required": False,
                "fallback": "skip_check",
            }
        ],
    },
}


def check(value):
    if not value:
        raise ValueError("invalid host observation")


def adapt_legacy(raw):
    legacy.project(raw)
    attempts = []
    for a in raw["attempts"]:
        attempts.append(
            {
                "service": a["service"][-1],
                "revision": a["revision"],
                "workload": a["workload"],
                "invocation": a["invocation"],
                "instance": a["instance"],
                "phase": a["state"],
                "exit_code": a["exit_code"],
                "liveness": "live" if a["state"] == "running" else "stopped",
                "drain": "unknown",
                "interfaces": [],
                "endpoints": [],
                "endpoint_coverage": "unknown",
            }
        )
    return {
        "schema": SCHEMA,
        "scope": list(LOCAL),
        "host": LOCAL_HOST,
        "kind": "snapshot",
        "coverage": "complete",
        "generation": 1,
        "sequence": raw["sequence"],
        "observed_ns": raw["as_of_ns"],
        "attempts": attempts,
    }


def decode(data):
    check(
        type(data) is dict
        and set(data)
        == {
            "schema",
            "scope",
            "host",
            "kind",
            "coverage",
            "generation",
            "sequence",
            "observed_ns",
            "attempts",
        }
    )
    check(
        data["schema"] == SCHEMA
        and data["scope"] == list(LOCAL)
        and data["host"] == LOCAL_HOST
    )
    check(data["kind"] == "snapshot" and data["coverage"] == "complete")
    for key in ("generation", "sequence", "observed_ns"):
        check(type(data[key]) is int and 0 < data[key] < 2**63)
    check(type(data["attempts"]) is list and len(data["attempts"]) <= 5)
    rows = []
    runs = set()
    active = set()
    for a in data["attempts"]:
        check(
            type(a) is dict
            and set(a)
            == {
                "service",
                "revision",
                "workload",
                "invocation",
                "instance",
                "phase",
                "exit_code",
                "liveness",
                "drain",
                "interfaces",
                "endpoints",
                "endpoint_coverage",
            }
        )
        for field in ("service", "revision"):
            legacy.spelling(a[field])
        workload = a["workload"]
        check(isinstance(workload, str))
        if len(workload) == 32:
            legacy.identifier(workload)
        else:
            legacy.spelling(workload)
        run = legacy.identifier(a["invocation"])
        check(run not in runs)
        runs.add(run)
        check(
            a["endpoints"] == []
            and a["interfaces"] == []
            and a["endpoint_coverage"] == "unknown"
            and a["drain"] == "unknown"
        )
        live = a["phase"] == "running"
        check(a["liveness"] == ("live" if live else "stopped"))
        code = a["exit_code"]
        if a["phase"] == "creation_failed":
            check(a["instance"] is None and code is None)
            continue
        check(live or a["phase"] == "exited")
        if live:
            check(code is None and workload not in active)
            active.add(workload)
        else:
            check(type(code) is int and 0 <= code <= 255)
        identity = Identity(
            LOCAL_HOST, a["service"], legacy.identifier(a["instance"]), run
        )
        rows.append(
            Replica(identity, a["revision"], (), frozenset(), live, None, workload)
        )
    return Frame(
        LOCAL,
        LOCAL_HOST,
        data["generation"],
        data["sequence"],
        "snapshot",
        tuple(rows),
        history=(json.dumps(data, sort_keys=True),),
    )


def project(data, receiver, received):
    frame = decode(data)
    check(receiver.apply((LOCAL, LOCAL_HOST), frame, received) == "accepted")
    view = receiver.freeze(LOCAL, received)
    placements = dict(view.hosts)[LOCAL_HOST].placements
    groups = {k: [] for k in CONTRACTS}
    for a in data["attempts"]:
        groups.setdefault((a["service"], a["revision"]), []).append(a["invocation"])
    services = []
    edges = []
    for (service, revision), runs in sorted(groups.items()):
        contract = CONTRACTS.get((service, revision))
        services.append(
            {
                "service": service,
                "revision": revision,
                "contract": contract,
                "attempts": len(runs),
                "running": sum(
                    p.row.live
                    for p in placements
                    if p.row.key.service == service and p.row.revision == revision
                ),
            }
        )
        if contract:
            edges.extend(dict(caller=service, **dep) for dep in contract["uses"])
    return {
        "source": "local",
        "schema": SCHEMA,
        "scope": LOCAL,
        "host": LOCAL_HOST,
        "generation": frame.generation,
        "sequence": frame.sequence,
        "observed_ns": data["observed_ns"],
        "received_ns": received,
        "revision": view.revision,
        "coverage": "checkpoint",
        "traffic": "unobserved",
        "services": services,
        "dependencies": edges,
        "attempts": data["attempts"],
        "instances": [
            {
                "instance": p.row.key.instance,
                "service": p.row.key.service,
                "invocation": p.row.key.invocation,
                "workload": p.row.workload,
                "revision": p.row.revision,
                "liveness": "live" if p.row.live else "stopped",
                "expires_ns": p.expires,
                "readiness": "unknown",
                "drain": "unknown",
                "endpoint_coverage": "unknown",
                "endpoints": [],
            }
            for p in placements
        ],
    }


def snapshots(stream):
    # Each reader lifetime covers one boot and one bounded checkpoint series.
    receiver = Receiver(LOCAL, [LOCAL_HOST], ttl=30_000_000_000)
    while line := stream.readline(4097):
        check(len(line) <= 4096 and line.endswith(b"\n"))
        data = json.loads(line, object_pairs_hook=legacy.unique)
        check(type(data) is dict)
        now = time.clock_gettime_ns(time.CLOCK_BOOTTIME)
        check(
            type(data.get("observed_ns")) is int
            and 0 <= now - data["observed_ns"] < 30_000_000_000
        )
        yield project(data, receiver, now)


def synthetic(case, host, caller=None):
    view = scenarios.scenario(case, collector_type=Synthetic)
    answer = replay.report(case, [host], caller, view=view)
    check(answer["answers"])
    return dict(source="synthetic", schema=SCHEMA, **answer)


def local_impact(view):
    # A single-host inventory cannot close the set of alternatives or
    # demonstrate a successful call. Show which live providers would leave.
    live = [p for p in view["instances"] if p["liveness"] == "live"]
    answers = []
    for edge in view["dependencies"]:
        providers = [p["instance"] for p in live if p["service"] == edge["provider"]]
        missing = ["caller path", "other host coverage"]
        if not any(p["service"] == edge["caller"] for p in live):
            missing.append("consumer placement")
        if providers:
            missing.extend(["interface readiness", "drain state"])
        answers.append(
            {**edge, "leaving": providers, "missing": missing, "impact": "unknown"}
        )
    return {
        "impact": "unknown",
        "reason": "Local inventory has no verified caller paths",
        "drain": [view["host"]],
        "answers": answers,
    }


def query(args):
    words = args.words
    if args.scenario:
        check(len(words) == 3 and words[:2] == ["impact", "drain"])
        return synthetic(args.scenario, words[2], args.caller)
    check(args.caller is None)
    view = next(snapshots(sys.stdin.buffer))
    if words == ["impact", "drain", "local"]:
        return {
            k: v
            for k, v in view.items()
            if k not in ("services", "instances", "attempts", "dependencies")
        } | local_impact(view)
    op = words[0]
    check(
        op in ("services", "instances", "dependencies", "consumers") and len(words) <= 2
    )
    tag = words[1] if len(words) == 2 else None
    check(tag is None or any(s["service"] == tag for s in view["services"]))
    category, key = {
        "services": ("services", "service"),
        "instances": ("instances", "service"),
        "dependencies": ("dependencies", "caller"),
        "consumers": ("dependencies", "provider"),
    }[op]
    result = {
        k: v
        for k, v in view.items()
        if k not in ("services", "instances", "attempts", "dependencies")
    }
    result[op] = [r for r in view[category] if tag is None or r[key] == tag]
    if op == "instances":
        result["attempts"] = [
            a for a in view["attempts"] if tag is None or a["service"] == tag
        ]
    if op == "dependencies":
        result["undeclared"] = [
            s["service"]
            for s in view["services"]
            if s["contract"] is None and tag in (None, s["service"])
        ]
    return result


def render(data, op):
    if data["source"] == "synthetic":
        print(
            f"Synthetic replay · {data['case']} · drain {','.join(data['drain'])} · revision {data['revision']}"
        )
        print("Caller  Operation                 Before     After      Impact")
        for a in data["answers"]:
            print("{:<8}{:<26}{:<11}{:<11}{}".format(*replay.fields(a)))
            for line in replay.lines(a["after"]):
                print(line)
        print("New requests only. No action taken.")
        return
    print(
        f"Local checkpoint · {'/'.join(data['scope'])} · sequence {data['sequence']} · traffic unobserved"
    )
    if op == "impact":
        print(data["impact"], data["reason"])
        for a in data["answers"]:
            print(
                a["caller"] + "." + a["operation"],
                "->",
                a["provider"] + "." + a["interface"],
                "·",
                len(a["leaving"]),
                "local replicas leaving · missing",
                ", ".join(a["missing"]),
            )
        return
    for r in data[op]:
        if op == "services":
            print(
                r["service"],
                r["revision"],
                r["running"],
                "running",
                "declaration missing" if r["contract"] is None else "declared",
            )
        elif op == "instances":
            print(
                r["service"],
                r["workload"],
                r["instance"],
                r["liveness"],
                "readiness unknown · drain unknown",
            )
        else:
            print(
                r["caller"],
                r["operation"],
                "->",
                r["provider"] + "." + r["interface"],
                "required" if r["required"] else "optional",
                r["fallback"],
            )
    for name in data.get("undeclared", []):
        print(name, "declaration missing")
    for attempt in data.get("attempts", []):
        if attempt["phase"] == "exited":
            print(
                attempt["workload"], attempt["invocation"], "exit", attempt["exit_code"]
            )
        if not attempt["instance"]:
            print(
                attempt["service"],
                attempt["invocation"],
                "creation failed · no Instance",
            )


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("words", nargs="+")
    parser.add_argument("--isolated", action="store_true")
    parser.add_argument("--scenario", choices=scenarios.CASES)
    parser.add_argument("--caller", choices=list("ADES"))
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    if args.isolated:
        legacy.check_isolation()
        for name in (
            "/var/lib/skifflet-stage10",
            "/run/skifflet-stage10",
            "/var/lib/skifflet-alpha1",
            "/run/skifflet-alpha1",
            "/var/lib/skifflet-stage9",
        ):
            check(not os.access(name, os.R_OK | os.X_OK))
    if args.words == ["catalog", "read"]:
        check(not args.scenario and not args.caller)
        for item in snapshots(sys.stdin.buffer):
            print(json.dumps(item), flush=True)
        return
    result = query(args)
    if args.json:
        print(json.dumps(result))
    else:
        render(result, args.words[0])


if __name__ == "__main__":
    main()
