"""Aggregate the already reviewed startup records without exposing VM identities."""

import csv
import sys
from collections import defaultdict
from pathlib import Path

CASES = {
    "exit0",
    "replacement",
    "retry",
    "claimed",
    "unclaimed",
    "cancel",
    "slow-direct",
    "slow-observed",
    "lost",
    "expiry",
    "exit42",
    "badexec",
    "fast-direct",
    "fast-observed",
    "armfail",
    "race",
}


def summarize(path):
    grouped = defaultdict(list)
    with path.open() as stream:
        for row in csv.DictReader(stream):
            grouped[row["case"]].append(row)
    if set(grouped) != CASES or any(len(v) != 100 for v in grouped.values()):
        raise ValueError("unexpected matrix")
    out = csv.writer(sys.stdout, lineterminator="\n")
    out.writerow(
        ["case", "attempts", "passed_gate", "expired", "waiting", "max_late_us"]
    )
    for case, rows in sorted(grouped.items()):
        gates = [int(r["gate"]) for r in rows]
        delays = [int(r["late_us"]) for r in rows if r["late_us"]]
        if (
            set(gates) - {0, 1, 2}
            or len(delays) != (0 if case == "armfail" else 100)
            or any(not 0 <= delay <= 2_000_000 for delay in delays)
        ):
            raise ValueError("unexpected timer or gate")
        out.writerow(
            [
                case,
                len(rows),
                gates.count(1),
                gates.count(2),
                gates.count(0),
                max(delays, default=""),
            ]
        )


if __name__ == "__main__":
    summarize(Path(sys.argv[1]))
