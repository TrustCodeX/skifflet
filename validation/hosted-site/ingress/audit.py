"""Replay the monotonic HTTPS trace. Every duration is in milliseconds."""

import itertools
import json
from pathlib import Path


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def audit(data):
    rows = data["reads"]
    events = data["events"]
    require(
        len(events) == 8
        and [e[1:] for e in events]
        == [[n, k] for n in "AB" for k in ["cut", "off", "return", "boot"]],
        "fault order",
    )
    times = [t for t, *_ in events]
    require(
        all(isinstance(t, int) and 0 < t < rows[-1][1] for t in times)
        and all(a < b for a, b in itertools.pairwise(times)),
        "fault timing",
    )
    failures = 0
    for i, (seq, start, end, status, result, owner) in enumerate(rows):
        require(
            seq == i and abs(start - i * 1000) < 500 and 0 <= end - start <= 4000,
            "observation gap or deadline",
        )
        if result == "ok":
            require(
                status == 200 and owner in ("A1", "A2", "B1", "B2"), "invalid success"
            )
            for n, j in [("A", 0), ("B", 4)]:
                if owner[0] == n:
                    require(
                        (owner[1] == "1" and end < times[j + 1])
                        or (owner[1] == "2" and start >= times[j + 3]),
                        "retired or impossible owner",
                    )
        else:
            require(
                owner is None and result in ("transport", "timeout", "tls", "http"),
                "evidence failure",
            )
            failures += 1
    verified = [row for row in rows if row[4] == "ok"]
    require(
        verified
        and verified[0][2] <= 3000
        and rows[-1][2] - verified[-1][2] <= 3000
        and all(0 < b[2] - a[2] <= 3000 for a, b in itertools.pairwise(verified)),
        "gap",
    )
    summary = {}
    for n, survivor, j in [("A", "B1", 0), ("B", "A2", 4)]:
        cut, off, restart, boot = times[j : j + 4]
        before = [r for r in rows if r[2] < cut]
        require(
            before and before[-1][-1] == n + "1" and cut - before[-1][2] < 1000,
            "idle cut",
        )
        require(
            any(r[-1] == survivor and r[2] < cut for r in rows), "survivor not seen"
        )
        window = [r for r in rows if off <= r[1] and r[2] < restart]
        good = [r for r in window if r[-1] == survivor]
        require(good and good[0][2] - off <= 15000, "handoff")
        streak = []
        best = 0
        for row in window:
            if row[-1] == survivor:
                streak.append(row)
                if len(streak) >= 30 and row[1] - streak[0][1] >= 30000:
                    best = max(best, len(streak))
            else:
                streak = []
        require(best, "survivor streak")
        returned = [
            r
            for r in rows
            if boot <= r[1]
            and r[2] < (times[4] if not j else float("inf"))
            and r[-1] == n + "2"
        ]
        require(returned and returned[0][2] - restart <= 180000, "recovery")
        summary[n] = {
            "handoff": good[0][2] - off,
            "successful": len(good),
            "streak": best,
            "recovery": returned[0][2] - restart,
        }
    return {"reads": len(rows), "failures": failures, "cuts": summary}


if __name__ == "__main__":
    print(audit(json.loads(Path(__file__).with_name("measurements.json").read_text())))
