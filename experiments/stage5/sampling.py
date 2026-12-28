"""Read-only Linux steady-state measurements for one stage 5 window."""
from pathlib import Path, PurePosixPath
import time

from analysis import GAUGES, ROLES, numeric, require

PROC = Path("/proc")
CGROUP = Path("/sys/fs/cgroup")
WINDOW_NS = 60_000_000_000
ENGINE = ("controller", "runtime", "shim")


def cpu_ticks(text):
    # user and nice already include guest and guest_nice.
    row = text.splitlines()[0].split()
    require(len(row) >= 9 and row[0] == "cpu", "missing aggregate CPU counters")
    ticks = tuple(map(int, row[1:9]))
    require(all(numeric(t) for t in ticks), "invalid CPU counters")
    return ticks


def cpu_usage(before, after):
    delta = [b - a for a, b in zip(before, after, strict=True)]
    require(len(delta) == 8 and min(delta) >= 0 and sum(delta) > 0, "CPU counter regression")
    user, nice, system, idle, wait, irq, softirq, steal = delta
    busy = user + nice + system + irq + softirq
    return round(1_000_000 * busy / (busy + idle + wait + steal))


def kib(text, name):
    rows = [line.split() for line in text.splitlines() if line.startswith(name + ":")]
    require(len(rows) == 1 and len(rows[0]) == 3 and rows[0][2] == "kB", "missing KiB gauge")
    value = int(rows[0][1])
    require(numeric(value), "invalid KiB gauge")
    return value


def identity(proc, pid):
    root = proc / str(pid)
    # comm can contain spaces, parentheses and newlines. Field 22 is starttime.
    stat = (root / "stat").read_text()
    fields = stat.rpartition(") ")[2].split()
    require(stat.startswith(f"{pid} (") and len(fields) >= 20 and fields[0] not in ("Z", "X"),
            "missing live process")
    group, = (root / "cgroup").read_text().splitlines()
    require(group.startswith("0::/") and ".." not in group.split("/"), "invalid unified cgroup")
    return int(fields[19]), PurePosixPath(group[4:])


def snapshot(proc, inventory):
    require(set(inventory) == set(ROLES), "incomplete process inventory")
    result = {}
    for role, pids in inventory.items():
        for pid in pids:
            require(numeric(pid) and pid > 0 and pid not in result, "invalid or repeated PID")
            result[pid] = (role, *identity(proc, pid))
    require(1 in result and result[1][0] == "systemd", "missing system manager")
    for role in ("systemd", "journal"):
        require(sum(item[0] == role for item in result.values()) == 1, "wrong supervisor count")
    return result


def cgroup_memory(cgroup, processes):
    # Count each leaf once. Reject nested roots instead of charging a subtree twice.
    groups = {}
    for role, _, path in processes.values():
        if role not in (*ENGINE, "workload"):
            continue
        bucket = "engine" if role in ENGINE else "workload"
        require(path.parts and not path.is_absolute(), "unexpected cgroup root")
        require(groups.setdefault(path, bucket) == bucket, "shared engine and workload cgroup")
    totals = {"engine": 0, "workload": 0}
    for path, bucket in groups.items():
        require(not any(parent in groups for parent in path.parents), "overlapping cgroup roots")
        value = int((cgroup / path / "memory.current").read_text())
        require(numeric(value), "invalid cgroup charge")
        totals[bucket] += value
    return {key + "_cgroup_kib": value // 1024 for key, value in totals.items()}


def sample(inventory, *, proc=PROC, cgroup=CGROUP):
    """Call the driver's independent role discovery twice. Never mark a trial verified."""
    observer_start = time.process_time_ns()
    initial = snapshot(proc, inventory())
    first = cpu_ticks((proc / "stat").read_text())
    start = time.monotonic_ns()
    time.sleep(WINDOW_NS / 1_000_000_000)
    elapsed = time.monotonic_ns() - start
    last = cpu_ticks((proc / "stat").read_text())
    require(elapsed >= WINDOW_NS, "short CPU window")

    info = (proc / "meminfo").read_text()
    used = kib(info, "MemTotal") - kib(info, "MemAvailable")
    require(used > 0, "invalid host memory")
    gauges = dict.fromkeys(GAUGES, 0)
    gauges.update(host_used_kib=used, cpu_busy_ppm=cpu_usage(first, last),
                  **cgroup_memory(cgroup, initial))
    for pid, (role, _, _) in initial.items():
        pss = kib((proc / str(pid) / "smaps_rollup").read_text(), "Pss")
        require(pss > 0, "missing PSS")
        gauges[role + "_count"] += 1
        gauges[role + "_pss_kib"] += pss
    require(initial == snapshot(proc, inventory()), "process or cgroup changed")
    overhead = (time.process_time_ns() - observer_start) // 1000
    return dict(gauges, elapsed_us=elapsed // 1000), {"observer_cpu_us": overhead}
