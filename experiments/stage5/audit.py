"""Check the private logs before exporting only the scheduled numeric observations."""
import argparse
import collections
import csv
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import tarfile

from analysis import KEY, numeric, plan, report, require, unique_fields, validate


def parse(text):
    return json.loads(text, object_pairs_hook=unique_fields)


def journal(text, expected):
    events = collections.defaultdict(list)
    for line in text.splitlines():
        if line.startswith("s5 "):
            mark = re.fullmatch(r"s5 (ready|check) ([0-9]{20})", line)
            require(mark, "malformed fixture output")
            events[mark[2]].append(mark[1])
    require(len(events) == expected and all(sorted(pair) == ["check", "ready"] for pair in events.values()),
            "wrong journal count or stream pairing")


def assert_profile(row):
    loaded = row["phase"] != "clean"
    n = row["density"]
    docker = loaded and row["engine"] == "docker"
    require(row["runtime_count"] == int(docker) and row["shim_count"] == (n if docker else 0),
            "unexpected runtime or shim inventory")
    require((row["engine_cgroup_kib"] > 0) == loaded and (row["workload_cgroup_kib"] > 0) == bool(n),
            "unexpected cgroup charge")
    require(all(t > 0 for key in ("release_us", "ready_us") for t in row[key]), "missing duration")
    if loaded:
        require(row["recovery_us"] > 0, "missing recovery duration")


def audit_archive(path, boot, expected):
    """Only the trial's own tar stream. No paths from the archive are extracted."""
    with tarfile.open(path, "r:gz") as tar:
        seen = {m.name for m in tar if m.isfile()}
        if not expected:
            require(not seen, "unexpected Skifflet state in reference trial")
            return
        ledger = "s5/controller.db"
        require(ledger in seen and tar.getmember(ledger).size <= 8 * 1024**2, "missing or oversized ledger")
        db = sqlite3.connect(":memory:")
        try:
            db.deserialize(tar.extractfile(ledger).read())
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA query_only=ON")
            require(db.execute("PRAGMA integrity_check").fetchall() == [("ok",)], "SQLite integrity")
            require(not db.execute("PRAGMA foreign_key_check").fetchall(), "SQLite foreign key")
            rows = db.execute("""SELECT token,intent,result,clean,instance,pid,start,manager
                                 FROM attempts LEFT JOIN bindings USING(token)""").fetchall()
        finally:
            db.close()
        require(len(rows) == expected, "wrong number of requests")
        tokens = {r[0] for r in rows}
        require(tokens == {f.split("/")[1] for f in seen if f.startswith("skifflet-stage1/")},
                "mismatched invocation directories")
        require(not any("/runtime/" in f for f in seen), "residual runtime evidence")
        require(len({r[4] for r in rows}) == len({r[7] for r in rows}) == expected, "reused binding")
        for token, intent, result, clean, instance, pid, start, manager in rows:
            def read(name):
                return tar.extractfile(f"skifflet-stage1/{token}/{name}").read().decode()

            def fields(name):
                return dict(line.split("=", 1) for line in read(name).splitlines())

            desc = parse(read("intent"))
            require(clean == 1 and desc == parse(intent) and desc["boot"] == boot
                    and desc["invocation"] == token and desc["reserved_instance"] == instance,
                    "intent drift")
            identity = dict(boot=boot, invocation=token, manager=manager, pid=str(pid), start=start)
            require(fields("created") == fields("handoff") == fields("start") == identity, "execution drift")
            require(fields("stop")["disposition"] == "caught", "unhandled stop")
            require(fields("result") == parse(result) == dict(
                boot=boot, invocation=token, manager=manager, result="success", kind="exited", status="0",
                writer=f"0::/skifflet.slice/skifflet-{token}.service/.control"), "mismatched result")


def read_guest(base, index, manifest, expected):
    lines = (base / f"guest-{index}.txt").read_text().splitlines()
    profile = [line for line in lines if line.startswith("vCPUs ")]
    require(len(profile) == 1 and profile[0] in {"vCPUs 1", "vCPUs 2", "vCPUs 4"}, "CPU profile")
    require((base / f"guest-{index}.clock").read_bytes() == b"", "clock anomaly")
    marker = f"MANIFEST {manifest}"
    require(lines.count(marker) == 1 and lines[-1] == f"PASS guest {index}", "incomplete guest")
    boot = lines[lines.index(marker) + 1]
    require(re.fullmatch("[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}", boot), "invalid boot")
    inputs = [line for line in lines if re.fullmatch("[a-f0-9]{64}  .+", line)]
    require(hashlib.sha256(("\n".join(inputs) + "\n").encode()).hexdigest() == manifest, "input drift")
    passes = [line for line in lines if line.startswith("PASS ")]
    require(passes[:-1] == ["PASS {engine} {phase} {density}".format(**row) for row in expected], "run sequence")
    rows = [parse(line.removeprefix("Sample ")) for line in lines if line.startswith("Sample ")]
    costs = [parse(line.removeprefix("Observer ")) for line in lines if line.startswith("Observer ")]
    for row, cost, key in zip(rows, costs, expected, strict=True):
        validate(row, key)
        assert_profile(row)
        require(row["elapsed_us"] < 63_000_000, "excessive clock drift")
        require(set(cost) == {"observer_cpu_us"} and numeric(cost["observer_cpu_us"]), "observer metadata")
    jobs = sum(row["density"] for row in expected)
    journal((base / f"guest-{index}.journal").read_text(), jobs)
    audit_archive(base / f"guest-{index}.private.tar.gz", boot, jobs if expected[0]["engine"] == "skifflet" else 0)
    return boot, rows, costs, profile[0]


def audit(base, manifest, count=10):
    schedule = list(plan())
    boots, samples, costs = set(), [], []
    require(1 <= count <= 10, "guest count")
    profiles = set()
    for index in range(count):
        boot, group, overhead, profile = read_guest(base, index, manifest, schedule[index * 5:index * 5 + 5])
        require(boot not in boots, "repeated boot")
        profiles.add(profile)
        require(len(profiles) == 1, "mixed CPU profiles")
        boots.add(boot)
        samples.extend(group)
        costs.extend(overhead)
    return samples, costs


def export(samples, costs, output):
    report(iter(samples))
    require(len(samples) == len(costs), "observer count")
    output.mkdir(parents=True, exist_ok=True)
    with (output / "series.jsonl").open("x") as out:
        for row in samples:
            print(json.dumps(row, separators=(",", ":")), file=out)
    with (output / "observer.csv").open("x") as out:
        writer = csv.writer(out, lineterminator="\n")
        writer.writerow((*KEY, "observer_cpu_us"))
        for row, cost in zip(samples, costs, strict=True):
            writer.writerow([row[k] for k in KEY] + [cost["observer_cpu_us"]])


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("private", type=Path)
    cli.add_argument("manifest")
    cli.add_argument("--guests", type=int, default=10)
    cli.add_argument("--export", type=Path)
    args = cli.parse_args()
    observations, overhead = audit(args.private, args.manifest, args.guests)
    if args.export:
        export(observations, overhead, args.export)
    print("Verified", args.guests, "boots,", len(observations), "windows and",
          sum(row["density"] for row in observations), "lifecycles")
