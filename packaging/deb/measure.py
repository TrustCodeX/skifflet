"""Observe three settled states and test the installed CLI on a fresh guest."""

import csv
import json
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path

BASE = Path("/var/lib/skifflet-alpha1")
CG = Path("/sys/fs/cgroup")
BIN = "/usr/bin/skifflet"


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def command(*args):
    return subprocess.check_output(args, text=True, timeout=15).strip()


def cli(*args):
    return json.loads(command(BIN, *args, "--json"))


def settled(state, ids):
    time.sleep(4)
    samples = []
    for _ in range(9):
        memory = {
            k: int(v.split()[0])
            for k, v in (
                line.split(":", 1)
                for line in Path("/proc/meminfo").read_text().splitlines()
            )
            if k in ("MemAvailable", "MemTotal")
        }
        total = memory["MemTotal"] - memory["MemAvailable"]
        controller = CG / "system.slice/skifflet.service"
        roots = [controller] if controller.exists() else []
        roots.extend(CG / "skifflet.slice" / f"skifflet-{i}.service" for i in ids)
        pids = {
            int(p)
            for root in roots
            for f in root.rglob("cgroup.procs")
            for p in f.read_text().split()
        }
        require(
            len(pids) == len(ids) + (state != "stopped"), "unexpected process count"
        )
        pss = 0
        for pid in pids:
            data = Path(f"/proc/{pid}/smaps_rollup").read_text().splitlines()
            pss += next(
                int(line.split()[1]) for line in data if line.startswith("Pss:")
            )
        samples.append((len(pids), pss, total))
        time.sleep(0.25)
    return [
        state,
        *(int(statistics.median(values)) for values in zip(*samples, strict=True)),
    ]


def inventory(ids):
    units = command(
        "systemctl",
        "list-units",
        "--no-legend",
        "--plain",
        "--no-pager",
        "skifflet*.service",
        "s8d*.timer",
        "s8d*.service",
    )
    return (
        sorted(line.split()[0] for line in units.splitlines()),
        command("ip", "route", "show", "table", "all"),
        [cli("inspect", i) for i in ids],
    )


def main():
    require(os.geteuid() == 0 and not (BASE / "ledger.db").exists(), "fresh guest")
    command(BIN, "doctor")
    require(
        command("systemctl", "show", "skifflet", "-p", "ActiveState", "--value")
        == "inactive",
        "manual activation",
    )
    rows = [settled("stopped", [])]
    command("systemctl", "start", "skifflet")
    rows.append(settled("idle", []))
    require(not cli("ps")["items"], "empty ledger")
    ids = []
    for name in ("checkout-a", "checkout-b"):
        ids.append(
            cli("run", name, "--revision", "v1", "--request", name)["invocation"]
        )
    for i in ids:
        for _ in range(120):
            if cli("inspect", i)["phase"] == "running":
                break
            time.sleep(0.05)
        else:
            raise TimeoutError("start")
    rows.append(settled("two-replicas", ids))
    before = inventory(ids)
    require(len(before[0]) == 3, "resident helper")
    result = cli("impact", "drain", "B", "--scenario", "baseline")
    require(result["source"] == "synthetic", "scenario source")
    expected = {"A": "reduced redundancy", "D": "blocked", "E": "unknown"}
    answers = {r["before"]["caller"]["host"]: r["impact"] for r in result["answers"]}
    require(
        all(answers[h] == state for h, state in expected.items()), "caller predictions"
    )
    cli("services")
    cli("instances", "checkout")
    require(before == inventory(ids), "query changed the host")
    for i in ids:
        cli("stop", i, "--request", "end-" + i)
        require(cli("wait", i)["result"]["code"] == 0, "stop")
        cli("rm", i, "--request", "remove-" + i)
    job = cli("run", "job-error", "--revision", "v1", "--request", "retained")[
        "invocation"
    ]
    require(cli("wait", job)["result"]["code"] == 42, "job")
    cli("rm", job, "--request", "remove-job")
    for _ in range(100):
        if all(cli("inspect", i)["clean"] for i in [*ids, job]):
            break
        time.sleep(0.1)
    else:
        raise TimeoutError("cleanup")
    require(cli("wait", job)["result"]["code"] == 42, "missing original result")
    time.sleep(4)
    command("systemctl", "stop", "skifflet")
    (BASE / "review-job").write_text(job)
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(["state", "processes", "pss_kib", "guest_used_kib"])
    writer.writerows(rows)


if __name__ == "__main__":
    main()
