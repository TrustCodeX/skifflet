"""Offline forecast. Only previously collected facts can enter the snapshot."""

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "stage10"), str(HERE.parent / "stage7")]

from impact import (
    Dependency,
    Interface,
    Observation,
    Operation,
    Route,
    Snapshot,
    assess,
)
from receiver import Frame, Reading, Receiver, Replica
from reports import Endpoint, Identity

from fixture import CALLERS, HOSTS, PORT, PROVIDERS, SCOPE, check

PARTITION = tuple(SCOPE)
CASES = ("stale", "direct", "replacement", "gateway")
TTL = 30


def ingest(receiver, sample):
    check(
        [v["principal"] for v in sample["reports"]] == list(HOSTS), "missing publisher"
    )
    for entry in sample["reports"]:
        f = entry["frame"]
        h = f["host"]
        at = entry["received"]
        svc, op = (
            ("payments", "charge") if h in PROVIDERS else ("checkout", "place_order")
        )
        check(
            0 < at <= sample["now"]
            and f["address"] == HOSTS[h]
            and f["port"] == PORT
            and f["binding"] == f["instance"] + "-tls"
            and f["interface"] == op
            and f["service"] == svc
            and f["workload"] == f"{svc}-{h}"
            and f["revision"] == "v1"
            and f["protocol"] == "tls-json"
            and f["network"] == "internal"
            and f["source"] == "fixture"
            and f["kind"] == "snapshot"
            and f["coverage"] == "complete"
            and f["liveness"] == "live"
            and f["drain"] == "accepting"
            and f["ready"] is True,
            "outside the fixed report profile",
        )
        key = Identity(h, svc, f["instance"], f["invocation"])
        ep = Endpoint(
            op, f["protocol"], f["network"], f"{f['address']}:{f['port']}", f["binding"]
        )
        reading = Reading(op, f["ready"], f["source"], at, at + TTL)
        row = Replica(
            key,
            f["revision"],
            (ep,),
            frozenset(),
            True,
            False,
            f["workload"],
            (reading,),
            ((ep.binding, at, at + TTL),),
        )
        frame = Frame(
            tuple(f["scope"]),
            h,
            f["generation"],
            f["sequence"],
            f["kind"],
            (row,),
            schema=f["schema"],
        )
        check(
            receiver.apply((PARTITION, entry["principal"]), frame, at) == "accepted",
            "report rejected",
        )
    inv = receiver.freeze(PARTITION, sample["now"])
    check(not inv.missing(), "incomplete inventory")
    return inv


def bindings(inv):
    return {
        p.row.key.host: p.row for svc in ("checkout", "payments") for p in inv.rows(svc)
    }


def route(rows, h, target, mode):
    via = ("B",) if mode == "gateway" and (h, target) == ("A", "C") else ()
    return Route(
        PARTITION,
        rows[h].key,
        "payments",
        rows[target].key,
        rows[target].endpoints[0],
        "internal",
        "static",
        "v1",
        "mtls-" + h,
        via,
    )


def validate_peer(reply, key):
    check(
        (reply["host"], reply["instance"]) == (key.host, key.instance),
        "wrong peer binding",
    )


def validate_path(reply, link, rows):
    if link.via:
        validate_peer(reply, rows["B"].key)
        if reply["status"] == "drained":
            check("upstream" not in reply, "drained relay forwarded")
            return
        check(reply["upstream"]["status"] == reply["status"], "relay status")
        reply = reply["upstream"]
    validate_peer(reply, link.target)


def forecast(sample, replacement=None):
    receiver = Receiver(PARTITION, HOSTS, ttl=TTL)
    inv = ingest(receiver, sample)
    rows = bindings(inv)
    mode = sample["mode"]
    check(mode in ("direct", "stale", "gateway"), "mode")
    evidence = []
    for item in sample["evidence"]:
        result = item["result"]
        at = item["at"]
        h = result["host"]
        check(
            h in CALLERS and result["status"] == "checked" and 0 < at <= inv.now,
            "observation",
        )
        validate_peer(result, rows[h].key)
        for dest, reply in result["paths"].items():
            link = route(rows, h, dest, mode)
            validate_path(reply, link, rows)
            if reply["status"] == "charged":
                evidence.append(
                    Observation(link, "client", at, "application", "success")
                )
            elif reply["status"] == "denied":
                evidence.append(
                    Observation(link, "policy", at, "authorization", "denied")
                )
            else:
                raise ValueError("unexpected path response")
    if replacement is not None:
        check(
            mode == "direct"
            and replacement["mode"] == "inventory"
            and not replacement["evidence"]
            and replacement["reports"][0]["received"] > inv.now,
            "replacement order",
        )
        inv = ingest(receiver, replacement)
        current = bindings(inv)
        check(
            [h for h in HOSTS if rows[h].key != current[h].key] == ["C"],
            "replacement identity",
        )
        rows = current
    routes = tuple(route(rows, h, t, mode) for h in CALLERS for t in PROVIDERS)
    deps = (Dependency("payments", "charge", True, "reject_payment"),)
    view = Snapshot(
        inv,
        (Operation("checkout", "v1", "place_order", deps),),
        (Interface("payments", "v1", "charge", "tls-json", None),),
        routes,
        tuple(evidence),
    )
    return {
        p.row.key.host: assess(view, p, "place_order", ["B"])
        for p in inv.rows("checkout")
    }


if __name__ == "__main__":
    print(
        json.dumps(
            forecast(*(json.loads(Path(f).read_text()) for f in sys.argv[1:])),
            sort_keys=True,
        )
    )
