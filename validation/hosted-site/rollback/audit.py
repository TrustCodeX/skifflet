"""Validate each closed interval before preparing the next read-only payload."""

import itertools
import json
import sys
from datetime import datetime
from pathlib import Path

if not Path(__file__).with_name("rebuild.py").is_file():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "rebuild"))

from rebuild import TOTAL, digest, encode, require, token

from roll import PLAN, validate


def handoff(rows, acks, run, events, prior):
    i = len(prior)
    require(i < len(PLAN), "extra stage")
    side, version, binary = PLAN[i]
    validate(run, rows, acks, TOTAL + i)
    require(
        [k for k, _ in events]
        == ["ready", "ack", *(["row"] * (TOTAL + i + 1)), "stable"],
        "incomplete guest",
    )
    info = events[0][1]
    require(
        (info["step"], info["os"], info["binary"], info["run"])
        == (i, version, binary, run)
        and info["recover"] is (version == 15)
        and info["kernel"] == "6.12.117+deb13-amd64",
        "wrong components",
    )
    require(info["prior"] == digest(acks), "stale input")
    for key in (
        "boot",
        "generation",
        "instance",
        "engine",
        "vm",
        "disk",
        "revision",
        "image",
    ):
        require(token(info[key], 64), "missing identity")
        for j, old in enumerate(prior):
            same = key in ("revision", "image") or (
                key in ("vm", "disk") and PLAN[j][0] == side
            )
            require((old[key] == info[key]) == same, "identity drift: " + key)
    result = [r for _, r in events[2:-1]]
    require(result[:-1] == rows, "history rewritten")
    out = acks + [events[1][1]]
    validate(run, result, out, TOTAL + i + 1)
    require(
        events[-1][1] == {"count": len(out), "probes": 21, "receipts": digest(out)},
        "missing stability",
    )
    return result, out, info


def monitor(path):
    stages = {}
    samples = []
    last = 0
    for line in path.read_text().splitlines():
        if not line.startswith("S88H "):
            continue
        _, stamp, kind, *args = line.split()
        clock = datetime.fromisoformat(stamp)
        require(
            clock.utcoffset() is not None and clock.utcoffset().total_seconds() == 0,
            "clock zone",
        )
        now = clock.timestamp()
        require(now >= last, "clock reversal")
        last = now
        if kind == "free":
            samples.append((now, int(args[0])))
        else:
            require(kind not in stages, "repeated stage")
            stages[kind] = now
    require(list(stages) == ["start", "ready", "stable", "off"], "missing transition")
    require(
        samples
        and samples[0][0] <= stages["start"]
        and samples[-1][0] >= stages["off"],
        "coverage",
    )
    require(
        all(0 < b[0] - a[0] < 12 for a, b in itertools.pairwise(samples)),
        "sampling gap",
    )
    low = min(m for _, m in samples)
    require(
        low >= 3200 and 18 <= stages["stable"] - stages["ready"] < 30, "monitor limits"
    )
    return stages, low


def review(root, count):
    require(0 <= count <= len(PLAN), "stage count")
    run = (root / "run").read_text().strip()

    def load(k):
        return json.loads((root / "export" / (k + ".json")).read_bytes())

    rows = load("base") + load("tail")
    acks = load("witness")
    validate(run, rows, acks, TOTAL)
    prior = []
    report = []
    off = None
    for i in range(count):
        p = root / str(i)
        lines = (p / "guest.log").read_text(errors="replace").splitlines()
        for mark in ("S84-boot", "S84-verified", "S84-complete"):
            require(lines.count(mark) == 1, "incomplete boot")
        require(
            not any(s.startswith(("S84-fail-", "S84-start-error-")) for s in lines),
            "failed trial",
        )
        events = [s.split(" ", 2)[1:] for s in lines if s.startswith("S88 ")]
        rows, acks, info = handoff(
            rows, acks, run, [(k, json.loads(v)) for k, v in events], prior
        )
        prior.append(info)
        t, low = monitor(p / "guard")
        if off is not None:
            require(off < t["start"] and t["ready"] - off <= 900, "overlap or deadline")
        report.append(
            {
                "step": i,
                "guest": PLAN[i][0],
                "os": f"0.{info['os']}.0",
                "engine_sha256": info["binary"],
                "recovery_tool_present": info["recover"],
                "confirmed": len(rows),
                "events": len(acks),
                "http_ok": 21,
                "minimum_free_mib": low,
                "boot_to_ready_s": round(t["ready"] - t["start"], 3),
                "off_to_ready_s": round(t["ready"] - off, 3) if off else None,
                "observed_s": round(t["stable"] - t["ready"], 3),
            }
        )
        off = t["off"]
    return report, rows, acks


if __name__ == "__main__":
    root = Path(sys.argv[1])
    if len(sys.argv) == 3:
        n = int(sys.argv[2])
        require(0 <= n < len(PLAN), "index")
        _, rows, acks = review(root, n)
        dest = root / str(n)
        dest.mkdir(mode=0o700)
        (dest / "rows.json").write_bytes(encode(rows))
        (dest / "acks.json").write_bytes(encode(acks))
    else:
        print(json.dumps(review(root, len(PLAN))[0], indent=2))
