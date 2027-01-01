"""Audit externally captured receipts and both paired guest transcripts."""

import itertools
import json
import re
import sys
from datetime import datetime
from pathlib import Path

from trial import N, require


def events(path):
    lines = path.read_text(errors="replace").splitlines()
    require(
        not any(
            x.startswith(("S85-ABORT", "S84-fail-", "S84-start-error-")) for x in lines
        ),
        "failed run",
    )
    if path.name != "cut.log":
        require(lines.count("S84-complete") == 1, "incomplete guest")
    else:
        require("S84-complete" not in lines, "orderly cut")
    require("S84-verified" in lines, "unverified inputs")
    return [json.loads(line[4:]) for line in lines if line.startswith("S85 ")]


def token(value):
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value)


def audit(cut, returned, neighbor, receipt):
    require([x["event"] for x in cut] == ["verified", "ack", "armed"], "missing cut")
    order = [x["event"] for x in returned]
    opt_in = "invocation" in cut[1]
    expected = ["verified", "readback"]
    if opt_in:
        expected.append("ready" if "ready" in order else "unavailable")
    require(
        order == [*expected, "return"],
        "missing return",
    )
    require(
        [x["event"] for x in neighbor]
        == ["verified", "ack", *(["probe"] * 181), "observed"],
        "observer coverage",
    )
    a, b, c = cut[1], returned[1], neighbor[1]
    hot = a["side"]
    require(
        hot in ("a", "b") and c["side"] == ("a" if hot == "b" else "b"), "wrong role"
    )
    require(a == receipt and b["side"] == hot, "witness")
    for series, mode in ((cut, "cut"), (returned, "return"), (neighbor, "witness")):
        for row in series:
            if row["event"] != "probe":
                require(
                    row["mode"] == mode and row["trial"] == a["trial"], "mode or run"
                )
                require(
                    all(row[k] == series[0][k] for k in ("side", "boot", "binding")),
                    "identity drift",
                )
    require(len({x["boot"] for x in (a, b, c)}) == 3, "boot reuse")
    require(a["binding"] == b["binding"] != c["binding"], "wrong disk")
    require(
        all(
            x["records"] == N and all(token(x[k]) for k in ("ack", "boot", "binding"))
            for x in (a, b, c)
        ),
        "incomplete receipt",
    )
    require(
        a["ack"] == b["ack"] != c["ack"] == neighbor[-1]["ack"],
        "missing or foreign records",
    )
    last = returned[-1]
    require(
        token(a["engine"])
        and token(c["engine"])
        and a["engine"] == last["engine"] != c["engine"] == neighbor[-1]["engine"],
        "installation mismatch",
    )
    fresh = False
    if opt_in:
        for k in ("invocation", "instance"):
            require(token(a[k]) and token(c[k]) and a[k] != c[k], "initial owner")
        if returned[2]["event"] == "ready":
            ready = returned[2]
            require(0 < ready["delay"] < 30, "startup deadline")
            for k in ("invocation", "instance"):
                require(
                    token(ready[k]) and ready[k] not in (a[k], c[k]), "stale process"
                )
            fresh = True
    probes = neighbor[2:-1]
    require(
        all(
            x["i"] == i and type(x["ms"]) in (int, float) and 0 <= x["ms"] < 5000
            for i, x in enumerate(probes)
        ),
        "missing or late probe",
    )
    require(
        180 <= neighbor[-1]["elapsed"] < 188 and 40 <= last["elapsed"] < 48,
        "window length",
    )
    require(type(last["hits"]) is int and 0 <= last["hits"] <= 41, "service responses")
    require(
        last["phase"] in ("recovery", "running", "failed", "stopped", "partial"),
        "unknown phase",
    )
    return {
        "side": hot,
        "rows": N,
        "probes": len(probes),
        "max_ms": max(x["ms"] for x in probes),
        "phase": last["phase"],
        "http_ok": last["hits"],
        "verified_replacement": fresh,
        "automatic_site": last["hits"] == 41
        and last["phase"] == "running"
        and (fresh or not opt_in),
    }


def observer(lines, hot):
    stages = []
    samples = []
    times = {}
    cold = "b" if hot == "a" else "a"
    for line in lines:
        if not re.match(r"^\d{4}-", line):
            continue
        stamp, action, *args = line.split()
        when = datetime.fromisoformat(stamp).timestamp()
        if action == "free":
            samples.append((when, int(args[0])))
        else:
            expected = (
                []
                if action == "finished"
                else [cold if action in ("watch", "observed") else hot]
            )
            require(args == expected, "guard side")
            stages.append(action)
            times[action] = when
    expected = ["watch", "cut", "off", "start", "data"]
    if "ready" in stages:
        expected.append("ready")
    require(
        stages == [*expected, "result", "observed", "finished"],
        "cut sequence",
    )
    require(list(times.values()) == sorted(times.values()), "clock moved")
    require(times["observed"] - times["watch"] >= 120, "neighbor coverage")
    require(
        len(samples) >= 2
        and samples[0][0] <= times["watch"]
        and samples[-1][0] >= times["observed"],
        "missing samples",
    )
    minimum = min(n for _, n in samples)
    require(minimum >= 3200, "reserve")
    gaps = [r[0] - l[0] for l, r in itertools.pairwise(samples)]
    require(min(gaps) >= 0 and max(gaps) < 12, "observer gap")
    return {
        "minimum_mib": minimum,
        "samples": len(samples),
        "max_gap_s": round(max(gaps), 3),
        "cut_to_ready_s": round(times["ready"] - times["cut"], 3)
        if "ready" in times
        else None,
        "cut_to_readback_s": round(times["data"] - times["cut"], 3),
    }


def check(path):
    ack = (path / "ack.txt").read_text().strip()
    require(ack.startswith("S85 "), "missing external receipt")
    result = audit(
        events(path / "cut.log"),
        events(path / "return.log"),
        events(path / "witness.log"),
        json.loads(ack[4:]),
    )
    guard = observer((path / "guard.log").read_text().splitlines(), result["side"])
    if result["verified_replacement"]:
        require(guard["cut_to_ready_s"] is not None, "missing readiness observation")
    else:
        guard["cut_to_ready_s"] = None
    return result | guard


def recovered(pair):
    return [x["side"] for x in pair] == ["a", "b"] and all(
        x["automatic_site"] and x["verified_replacement"] for x in pair
    )


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("usage: python3 -B audit.py RUN_A RUN_B")
    pair = [check(Path(p)) for p in sys.argv[1:]]
    require([x["side"] for x in pair] == ["a", "b"], "both directions required")
    print(json.dumps(pair, indent=2))
    if not recovered(pair):
        sys.exit("BLOCKED: automatic site recovery")
