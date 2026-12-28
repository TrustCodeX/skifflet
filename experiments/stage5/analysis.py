"""Offline stage 5 plan and paired statistics. No guest or engine access."""
import argparse
import csv
import json
from collections import defaultdict
from statistics import median
import sys

ENGINES = ("skifflet", "docker")
PHASES = (("clean", 0), ("idle", 0), ("loaded", 1), ("loaded", 10), ("loaded", 100))
ROLES = ("controller", "runtime", "shim", "workload", "systemd", "journal")
GAUGES = ("host_used_kib", "engine_cgroup_kib", "workload_cgroup_kib", "cpu_busy_ppm") + tuple(
    f"{role}_{metric}" for role in ROLES for metric in ("count", "pss_kib")
)
KEY = ("round", "position", "engine", "phase", "density")
TIMES = ("ready_us", "release_us")


def require(value, reason):
    if not value:
        raise ValueError(reason)


def plan(rounds=5):
    require(rounds >= 5, "at least five rounds required")
    for number in range(1, rounds + 1):
        order = ENGINES if number % 2 else reversed(ENGINES)
        for position, engine in enumerate(order, 1):
            for phase, density in PHASES:
                yield dict(zip(KEY, (number, position, engine, phase, density)), window_s=60)


def numeric(n):
    return type(n) is int and 0 <= n < 2 ** 63


def validate(row, expected):
    require(type(row) is dict and row.keys() == set(expected) | set(GAUGES) | set(TIMES)
            | {"recovery_us", "elapsed_us", "verified"}, "missing or unexpected fields")
    require(all(type(row[k]) is type(v) and row[k] == v for k, v in expected.items()), "wrong run order")
    require(row["verified"] is True, "unverified trial")
    require(numeric(row["elapsed_us"]) and row["elapsed_us"] >= 60_000_000, "short CPU window")
    require(all(numeric(row[k]) for k in GAUGES), "invalid gauge")
    require(row["host_used_kib"] > 0 and row["cpu_busy_ppm"] <= 1_000_000, "invalid host sample")
    n = row["density"]
    for role in ROLES:
        require((row[f"{role}_count"] == 0) == (row[f"{role}_pss_kib"] == 0), "incomplete PSS")
    require(row["systemd_count"] == row["journal_count"] == 1, "missing manager or journal")
    require(row["workload_count"] == n, "workload count mismatch")
    if row["phase"] == "clean":
        require(row["recovery_us"] is None and not any(row[f"{r}_count"] for r in ROLES[:3]),
                "engine present on clean host")
    else:
        require(row["controller_count"] == 1 and numeric(row["recovery_us"]), "missing controller recovery")
    for key in TIMES:
        values = row[key]
        require(type(values) is list and len(values) == n and all(map(numeric, values)), "missing timing")


def unique_fields(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "duplicate JSON key")
    return obj


def report(rows, rounds=5):
    """Each round contributes one value per cell, regardless of density."""
    samples = defaultdict(list)
    baseline = {}
    for expected in plan(rounds):
        row = next(rows, None)
        validate(row, expected)
        number, engine, phase, density = (row[k] for k in ("round", "engine", "phase", "density"))
        pair = (number, engine)
        measures = {("observed", k): row[k] for k in (*GAUGES, "elapsed_us")}
        if phase == "clean":
            baseline[pair] = row
        else:
            measures["observed", "recovery_us"] = row["recovery_us"]
            prior = baseline[pair]
            if phase == "idle":
                for k in GAUGES:
                    measures["fixed", k] = row[k] - prior[k]
                baseline[pair] = row
            else:
                for k in GAUGES:
                    measures["per_workload", k] = (row[k] - prior[k]) / density
                for k in TIMES:
                    measures["within_run_median", k] = median(row[k])
        for (view, metric), value in measures.items():
            samples[phase, density, view, metric, engine].append(value)
    require(next(rows, None) is None, "extra row")
    result = []
    for phase, density, view, metric in sorted({key[:4] for key in samples}):
        skifflet, docker = [samples[phase, density, view, metric, engine] for engine in ENGINES]
        delta = [a - b for a, b in zip(skifflet, docker, strict=True)]
        for label, data in zip((*ENGINES, "skifflet_minus_docker"), (skifflet, docker, delta)):
            result.append((phase, density, view, metric, label, len(data), min(data), median(data), max(data)))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int, default=5)
    parser.add_argument("--samples", type=argparse.FileType("r"), help="ordered private JSONL observations")
    args = parser.parse_args()
    writer = csv.writer(sys.stdout, lineterminator="\n")
    if args.samples is None:
        rows = list(plan(args.rounds))
        writer.writerow((*KEY, "window_s"))
        writer.writerows(row.values() for row in rows)
    else:
        observations = (json.loads(line, object_pairs_hook=unique_fields) for line in args.samples)
        summary = report(observations, args.rounds)
        writer.writerow(("phase", "density", "view", "metric", "series", "rounds", "min", "median", "max"))
        writer.writerows(summary)


if __name__ == "__main__":
    main()
