"""Replay public relative timings and count invariants without guest access."""

import itertools
import json
from pathlib import Path

from orders import check


def audit(events):
    check(events[0] == {"event": "controls", "count": 2}, "controls")
    cursor = 2
    epoch = 3
    report = {}
    remaining = events[1:]
    for target, survivor in (("A", "B"), ("B", "A")):
        rows = [r for r in remaining if r["target"] == target]
        check(remaining[: len(rows)] == rows, "order")
        remaining = remaining[len(rows) :]
        markers = [r for r in rows if r["event"] != "ack"]
        check(
            [r["event"] for r in markers]
            == ["cut", "off", "restart", "boot", "prefix", "caught", "equal"],
            "incomplete trial",
        )
        cut, off, restart, _boot, prefix, caught, equal = markers
        check(all(a["ms"] < b["ms"] for a, b in itertools.pairwise(markers)), "markers")
        check(
            all(a["ms"] <= b["ms"] for a, b in itertools.pairwise(rows)), "clock order"
        )
        acks = [r for r in rows if r["event"] == "ack"]
        before = [r for r in acks if r["ms"] < cut["ms"]]
        check(
            before
            and before[-1]["writer"] == target
            and cut["ms"] - before[-1]["ms"] < 1500,
            "idle cut",
        )
        active = target
        for i, row in enumerate(acks):
            cursor += 1
            check(i == row["seq"] and abs(i * 1000 - row["issued"]) < 500, "cadence")
            check(0 <= row["ms"] - row["issued"] < 15000, "deadline")
            check(row["count"] == cursor, "missing receipt")
            if row["changed"]:
                check(
                    active == target and cut["ms"] <= row["ms"] < restart["ms"],
                    "promotion",
                )
                epoch += 1
                active = survivor
            check(row["writer"] == active and row["epoch"] == epoch, "writer")
            if row["issued"] >= off["ms"]:
                check(active == survivor, "retired writer")
        alone = [
            r for r in acks if r["issued"] >= off["ms"] and r["ms"] < restart["ms"]
        ]
        check(
            len(alone) >= 30 and alone[-1]["ms"] - alone[0]["ms"] >= 30000,
            "isolated coverage",
        )
        delay = alone[0]["ms"] - off["ms"]
        check(delay <= 15000, "failover")
        minimum = max(r["count"] for r in acks if r["writer"] == target)
        check(
            minimum <= prefix["size"] < prefix["total"] == caught["count"] <= cursor,
            "prefix",
        )
        check(
            max(r["count"] for r in acks if r["ms"] < prefix["ms"]) == prefix["total"]
            and not any(prefix["ms"] <= r["ms"] <= caught["ms"] for r in acks)
            and cursor > caught["count"],
            "catch-up boundary",
        )
        check(caught["ms"] - restart["ms"] <= 180000, "catch-up")
        check(
            equal["count"] == cursor and equal["errors"] >= 1 and rows[-1] == equal,
            "verification",
        )
        report[target] = {
            "acknowledged": len(acks),
            "alone": len(alone),
            "first_ms": delay,
            "prefix": prefix["size"],
            "replayed": prefix["total"] - prefix["size"],
            "recovery_ms": caught["ms"] - restart["ms"],
            "max_gap_ms": max(b["ms"] - a["ms"] for a, b in itertools.pairwise(acks)),
            "max_ms": max(r["ms"] - r["issued"] for r in acks),
        }
    check(not remaining, "other targets")
    return report


if __name__ == "__main__":
    print(
        audit(
            [
                json.loads(s)
                for s in Path(__file__)
                .with_name("measurements.jsonl")
                .read_text()
                .splitlines()
            ]
        )
    )
