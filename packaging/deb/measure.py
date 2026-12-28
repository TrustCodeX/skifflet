"""Observe three settled states and test the installed CLI on a fresh guest."""

import csv
import json
import os
import socket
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
    residents = set()
    transient_sets = []
    if state != "stopped":
        residents.add(
            int(command("systemctl", "show", "skifflet", "-p", "MainPID", "--value"))
        )
    for i in ids:
        fields = dict(
            line.split("=", 1)
            for line in (BASE / i / "created").read_text().splitlines()
        )
        residents.add(int(fields["pid"]))
    require(
        len(residents) == len(ids) + (state != "stopped") and 0 not in residents,
        "resident bindings",
    )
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
        require(residents <= pids, "lost resident")
        transient_sets.append(pids - residents)
        pss = 0
        for pid in residents:
            data = Path(f"/proc/{pid}/smaps_rollup").read_text().splitlines()
            pss += next(
                int(line.split()[1]) for line in data if line.startswith("Pss:")
            )
        samples.append((pss, total))
        time.sleep(0.25)
    require(not set.intersection(*transient_sets), "unexpected resident helper")
    return [
        state,
        len(residents),
        max(map(len, transient_sets)),
        *(int(statistics.median(values)) for values in zip(*samples, strict=True)),
    ]


def routes():
    table = json.loads(command("ip", "-j", "route", "show", "table", "all"))
    expiry = {}
    for route in table:
        if route.get("protocol") == "ra" and "expires" in route:
            remaining = route.pop("expires")
            key = json.dumps(route, sort_keys=True)
            require(key not in expiry and remaining > 0, "ambiguous route lifetime")
            expiry[key] = time.monotonic() + remaining
    return table, expiry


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
        routes(),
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
    # Subscribe before the first snapshot. Reject any IPv4/IPv6 route event,
    # including a transient change that disappears before the second read.
    with socket.socket(
        socket.AF_NETLINK, socket.SOCK_RAW, socket.NETLINK_ROUTE
    ) as sock:
        sock.bind((0, 0x40 | 0x400))  # RTMGRP_IPV4_ROUTE | RTMGRP_IPV6_ROUTE
        before = inventory(ids)
        require(len(before[0]) == 3, "resident helper")
        result = cli("impact", "drain", "B", "--scenario", "baseline")
        require(result["source"] == "synthetic", "scenario source")
        expected = {"A": "reduced redundancy", "D": "blocked", "E": "unknown"}
        answers = {
            r["before"]["caller"]["host"]: r["impact"] for r in result["answers"]
        }
        require(
            all(answers[h] == state for h, state in expected.items()),
            "caller predictions",
        )
        cli("services")
        cli("instances", "checkout")
        after = inventory(ids)
        sock.setblocking(False)
        try:
            sock.recv(65536)
        except BlockingIOError:
            pass
        else:
            raise ValueError("kernel reported a route change")
    require(before[0] == after[0], "unit inventory changed")
    require(before[2] == after[2], "invocation changed")
    require(before[1][0] == after[1][0], "routing table changed")
    first, last = before[1][1], after[1][1]
    # Kernel RA lifetimes are whole seconds remaining. Compare their
    # monotonic expiry times, allowing one second of rounding and read cost.
    require(first.keys() == last.keys(), "route lifetime inventory changed")
    require(all(abs(first[k] - last[k]) < 1.1 for k in first), "route expiry changed")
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
    writer.writerow(
        [
            "state",
            "residents",
            "peak_extra_processes",
            "resident_pss_kib",
            "guest_used_kib",
        ]
    )
    writer.writerows(rows)


if __name__ == "__main__":
    main()
