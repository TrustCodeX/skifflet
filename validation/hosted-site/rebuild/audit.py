"""Keep the source transcript private. Only print aggregate measurements."""

import itertools
import json
import sys
from datetime import datetime
from pathlib import Path

from rebuild import BASE, TOTAL, digest, encode, require, token, validate


def parse(path, mode, run):
    lines = path.read_text(errors="replace").splitlines()
    for label in ("S84-boot", "S84-verified", "S84-complete"):
        require(lines.count(label) == 1, "incomplete boot")
    require(
        not any(line.startswith(("S84-fail-", "S84-start-error-")) for line in lines),
        "guest failed",
    )
    events = [line.split(" ", 2)[1:] for line in lines if line.startswith("S87 ")]
    kinds = (
        ["ack"] * BASE
        + ["base"] * BASE
        + ["ack"] * (TOTAL - BASE)
        + ["tail"] * (TOTAL - BASE)
        if mode == "source"
        else ["rejected", "parity"]
    )
    require([k for k, _ in events] == kinds + ["ready", "stable"], "event sequence")
    values = [json.loads(v) for _, v in events]
    info = values[-2]
    require(
        info["run"] == run and info["mode"] == mode and values[-1] == 21, "wrong trial"
    )
    require(
        all(
            token(info[k], 64)
            for k in (
                "engine",
                "generation",
                "revision",
                "image",
                "receipts",
                "instance",
                "vm",
                "disk",
                "boot",
            )
        ),
        "identity",
    )
    if mode == "source":
        base, tail, acks = (
            [json.loads(v) for k, v in events if k == key]
            for key in ("base", "tail", "ack")
        )
        validate(run, base, tail, acks)
        require(info["receipts"] == digest(acks), "changed receipt")
        return info, [base, tail, acks]
    require(values[:2] == ["corrupt", info["receipts"]], "rejection or readback")
    return info, None


def extract(folder, run):
    _, parts = parse(folder / "source.log", "source", run)
    dest = folder / "export"
    dest.mkdir(mode=0o700)
    for key, part in zip(("base", "tail", "witness"), parts, strict=True):
        (dest / (key + ".json")).write_bytes(encode(part))


def stages(path, mode):
    steps = {}
    samples = []
    for line in path.read_text().splitlines():
        if not line.startswith("S87H "):
            continue
        _, stamp, key, *args = line.split()
        clock = datetime.fromisoformat(stamp)
        require(
            clock.tzinfo is not None and clock.utcoffset().total_seconds() == 0,
            "UTC clock",
        )
        moment = clock.timestamp()
        if key == "free":
            samples.append((moment, int(args[0])))
        else:
            require(key not in steps, "duplicate stage")
            steps[key] = moment
    expected = (
        ["start"]
        + (["rejected", "parity"] if mode == "replacement" else [])
        + ["ready", "stable", "off"]
    )
    require(
        list(steps) == expected and list(steps.values()) == sorted(steps.values()),
        "host chronology",
    )
    require(
        bool(samples)
        and samples[0][0] <= steps["start"]
        and samples[-1][0] >= steps["off"],
        "coverage",
    )
    require(
        all(0 < b[0] - a[0] < 12 for a, b in itertools.pairwise(samples)),
        "sampling gap",
    )
    low = min(m for _, m in samples)
    require(low >= 3200, "reserve")
    require(18 <= steps["stable"] - steps["ready"] < 30, "probe window")
    return steps, low


def compare(a, b):
    for k in ("receipts", "run", "revision", "image"):
        require(a[k] == b[k], "changed " + k)
    for k in ("vm", "disk", "boot", "engine", "generation", "instance"):
        require(a[k] != b[k], "reused " + k)


def audit(folder, run):
    a, parts = parse(folder / "source.log", "source", run)
    b, _ = parse(folder / "replacement.log", "replacement", run)
    compare(a, b)
    for key, part in zip(("base", "tail", "witness"), parts, strict=True):
        require(
            (folder / "export" / (key + ".json")).read_bytes() == encode(part),
            "archive drift",
        )
    before, low = stages(folder / "source.guard", "source")
    after, other = stages(folder / "replacement.guard", "replacement")
    require(
        0 < after["start"] - before["off"] and after["ready"] - before["off"] <= 900,
        "restore budget",
    )
    return {
        "backup": BASE,
        "replayed": TOTAL - BASE,
        "receipts": TOTAL,
        "events": TOTAL,
        "corrupt_copy_rejected": True,
        "new_identities": True,
        "revision_match": True,
        "probes_per_guest": 21,
        "minimum_free_mib": [low, other],
        "seconds_after_source_off": {
            k: round(t - before["off"], 3) for k, t in after.items()
        },
    }


if __name__ == "__main__":
    _, op, root, trial = sys.argv
    require(op in ("extract", "audit"), "unknown mode")
    if op == "extract":
        extract(Path(root), trial)
    else:
        print(json.dumps(audit(Path(root), trial), indent=2))
