"""One HTTP service, scoped to authorized Compose slots on enrolled hosts."""

import json
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
if not (HERE / "receiver.py").exists():
    sys.path.extend(str(HERE.parent / stage) for stage in ("stage7", "stage10"))

from receiver import SCHEMA, Frame, Reading, Receiver, Replica
from reports import Endpoint, Identity

SCOPE = ("skifflet", "pilot", "synthetic")
SERVICE = "pulse"
INTERFACE = "http"
TTL = 15_000_000_000
LIMIT = 2048
FIELDS = {
    "schema",
    "scope",
    "host",
    "kind",
    "coverage",
    "generation",
    "sequence",
    "observed",
    "service",
    "revision",
    "instance",
    "invocation",
    "image",
    "interface",
    "binding",
    "address",
    "ready",
}


def require(condition):
    if not condition:
        raise ValueError("Invalid Pulse catalog evidence")


def identifier(value, length):
    return (
        isinstance(value, str)
        and len(value) == length
        and re.fullmatch("[a-f0-9]+", value)
    )


def validate(report, host, image):
    require(isinstance(report, dict) and report.keys() == FIELDS)
    require(
        report["schema"] == SCHEMA
        and report["scope"] == list(SCOPE)
        and report["host"] == host
        and report["service"] == SERVICE
        and report["kind"] == "snapshot"
        and report["coverage"] == "complete"
        and report["interface"] == INTERFACE
        and report["address"] == "127.0.0.1:18080"
    )
    require(
        report["image"] == image
        and re.fullmatch(r"fixture/http@sha256:[0-9a-f]{64}", image)
    )
    for field in ("generation", "sequence", "observed"):
        require(type(report[field]) is int and 0 < report[field] < 2**63)
    require(report["generation"] <= report["observed"])
    require(all(identifier(report[k], 32) for k in ("instance", "invocation")))
    require(all(identifier(report[k], 64) for k in ("revision", "binding")))
    require(report["ready"] is None or type(report["ready"]) is bool)
    return report


def unique(pairs):
    require(len(dict(pairs)) == len(pairs))
    return dict(pairs)


def decode(raw):
    require(len(raw) <= LIMIT)
    return json.loads(raw, object_pairs_hook=unique)


def frame(report):
    observed = report["observed"]
    ends = observed + TTL
    host = report["host"]
    ready = report["ready"]
    key = Identity(host, SERVICE, report["instance"], report["invocation"])
    endpoint = Endpoint(
        INTERFACE, "http", "loopback", report["address"], report["binding"]
    )
    reading = Reading(INTERFACE, ready, "compose-health", observed, ends)
    row = Replica(
        key,
        report["revision"],
        (endpoint,),
        frozenset([INTERFACE]) if ready else frozenset(),
        True,
        False,
        "web/1",
        (reading,),
        ((endpoint.binding, observed, ends),),
    )
    return Frame(
        SCOPE, host, report["generation"], report["sequence"], "snapshot", (row,)
    )


class Membership:
    """The relay inventory authorizes senders. Only the receiver supplies members."""

    def __init__(self, hosts, image):
        self.receiver = Receiver(SCOPE, hosts, ttl=TTL)
        self.image = image
        self.deadlines = {}

    def update(self, host, report):
        validate(report, host, self.image)
        now = time.time_ns()
        age = now - report["observed"]
        require(-1_000_000_000 <= age < TTL)
        result = self.receiver.apply((SCOPE, host), frame(report), now)
        if result == "accepted":
            self.deadlines[host] = time.monotonic_ns() + TTL - max(0, age)
        elif result != "ignored":
            raise ValueError("Rejected catalog snapshot")
        return result

    def inspect(self, host):
        now = time.time_ns()
        if now < self.receiver.clock:
            return "clock", None
        view = self.receiver.freeze(SCOPE, now)
        state = dict(view.hosts)[host]
        if state.gap:
            return "unknown", None
        if time.monotonic_ns() >= self.deadlines.get(host, 0) or host in view.missing():
            return "expired", None
        for placement in view.rows(SERVICE):
            row = placement.row
            if row.key.host != host or view.uncertainty(placement):
                continue
            if (
                row.live is not True
                or row.draining is not False
                or not row.addresses(now)
            ):
                return "unknown", None
            ready = row.readiness(INTERFACE, now)
            if ready is not True:
                return ("unready" if ready is False else "unknown"), None
            return "ready", (
                row.key.instance,
                row.key.invocation,
                row.revision,
                row.endpoints[0].binding,
            )
        return "unknown", None
