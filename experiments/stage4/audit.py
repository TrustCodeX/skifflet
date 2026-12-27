"""Offline validation of the private stage 4 evidence. Only aggregate counters leave the guest."""
import csv
import hashlib
import json
from pathlib import Path
import posixpath
import re
import sys

BASE = Path("/var/lib/skifflet-stage1")
REPORTS = Path("/var/lib/skifflet-stage4")
CASES = ("controller", "missing", "deny", "cpu", "memory", "pids")
REJECT = {"controller": "no-pids-controller", "missing": "missing-leaf"}
MARKER = {"deny": "denied", "cpu": "cpu", "memory": "memory", "pids": "pids-full"}
LIMITS = {"cpu.max": "50000 100000", "memory.max": "67108864", "pids.max": "32"}
OK = ("success", "exited", "0")


def check(ok, why):
    if not ok:
        raise ValueError(why)


def token(value):
    check(re.fullmatch("[0-9a-f]{32}", value), "invalid ID")
    return value


def load(path):
    return json.loads(path.read_text())


def fields(body):
    items = [line.split("=", 1) for line in body.splitlines()]
    result = dict(items)
    check(len(items) == len(result), "duplicate field")
    return result


def record(path):
    return fields(path.read_text())


def config(template, uid, case):
    check(case in (*CASES, "neighbor"), "unsupported case")
    rendered = template.replace("@ID@", token(uid)).replace("@MODE@", case)
    if case == "pids":
        check(rendered.count('"pause",') == 1, "template drift")
        rendered = rendered.replace('"pause",', '"fork", "pause",')
    return rendered


def counters(files):
    def value(name, key):
        values = dict(row.split() for row in files[name].splitlines())
        return int(values[key])
    return dict(cpu=value("cpu.stat", "nr_throttled"), pids=value("pids.events", "max"),
                oom=value("memory.events.local", "oom"), kills=value("memory.events.local", "oom_kill"),
                memory=value("memory.events.local", "max"), populated=value("cgroup.events", "populated"))


def outcome(case, result, before, after):
    if case in REJECT:
        check(result == ("exit-code", "exited", "78"), "admission failure not attributed")
        return {}
    check(before["populated"] == 1 and after["populated"] == 0, "workload occupancy")
    delta = {k: after[k] - v for k, v in before.items() if k != "populated"}
    check(all(v >= 0 for v in delta.values()), "counter reset")
    if case == "memory":
        check(result in (("oom-kill", "killed", "KILL"), ("signal", "killed", "KILL"))
              and delta["memory"] > 0 and delta["oom"] > 0 and delta["kills"] == 1,
              "missing local memory pressure or ambiguous kill")
    else:
        check(delta["memory"] == delta["oom"] == delta["kills"] == 0, "unexpected memory pressure")
    if case == "pids":
        check(result == ("timeout", "killed", "KILL") and delta["pids"] > 0, "missing PID denial or forced stop")
    else:
        check(delta["pids"] == 0, "unexpected PID pressure")
    if case == "cpu":
        check(delta["cpu"] > 0, "CPU quota never throttled")
    if case in ("cpu", "neighbor", "deny"):
        check(result == OK, "expected graceful stop")
    return delta


def streams(rows, windows):
    totals = []
    for kind in ("out", "err"):
        prefix = f"stage4 {kind} "
        data = [(t, line[len(prefix):]) for t, line in rows if line.startswith(prefix)]
        count = len(data) - 1
        check(count > 0 and data[-1][1] == f"end {count}", "missing neighbor tail")
        check(all(s == str(n) for n, (_, s) in enumerate(data[:-1], 1)), "neighbor sequence gap")
        times = [t for t, _ in data[:-1]]
        check(times == sorted(times), "journal time reversed")
        previous = 0
        for start, stop in windows:
            check(previous < start < stop and any(start < t < stop for t in times), "no progress during fault")
            previous = stop
        totals.append(count)
    check(totals[0] == totals[1] and len(rows) == sum(totals) + 2, "neighbor streams differ")
    return totals[0]


def mutations(lines, unit):
    """Check decoded descriptor paths and mutating opens, including failed calls."""
    root = "/sys/fs/cgroup"
    own = f"{root}/skifflet.slice/{unit}"
    allowed = {own + "/cgroup.subtree_control", own + "/workload"}
    allowed.update(own + "/workload/" + k for k in (*LIMITS, "cgroup.procs"))
    targets = []
    for line in lines:
        if root not in line:
            continue
        op = line.partition("(")[0]
        if op in ("open", "openat", "openat2"):
            if not re.search(r"O_(WRONLY|RDWR|TRUNC|CREAT|APPEND)", line):
                continue
        elif op not in ("mkdir", "mkdirat", "rmdir", "unlink", "unlinkat", "rename", "renameat",
                        "renameat2", "write", "writev", "pwrite64", "truncate", "ftruncate", "creat"):
            continue
        if op in ("write", "writev", "pwrite64", "ftruncate"):
            match = re.match(r"\w+\(\d+<([^>]+)>", line)
            # A log or metadata write may contain a cgroup path in its payload.
            if not match or not match[1].startswith(root):
                continue
            paths = [match[1]]
        else:
            paths = re.findall(r'"([^"]+)"', line)
            if paths and not paths[0].startswith("/"):
                base = re.search(r"<(/sys/fs/cgroup[^>]*)>", line.partition('"')[0])
                if base:
                    paths[0] = base[1] + "/" + paths[0]
        for path in paths:
            if path.startswith(root + "/") or path == root:
                check(posixpath.normpath(path) == path and path in allowed, "write outside assigned files")
                targets.append(path.removeprefix(own + "/"))
    return targets


def trace(path, phase, unit, case):
    files = list(path.glob(f"{phase}.trace.*"))
    check(files and any(f.stat().st_size for f in files), "missing syscall evidence")
    targets = [name for f in files for name in mutations(f.read_text(errors="replace").splitlines(), unit)]
    if phase == "cleanup":
        check(not targets, "cleanup touched collected cgroup")
    else:
        check("cgroup.subtree_control" in targets and "workload" in targets, "setup trace incomplete")
        if case not in REJECT:
            check(all("workload/" + k in targets for k in (*LIMITS, "cgroup.procs")), "missing attachment trace")
        else:
            check("workload/cgroup.procs" not in targets, "admission permitted attachment")
    return len(targets)


def identity(path, profile, case):
    intent = load(path / "intent")
    uid = token(path.name)
    unit = f"skifflet-{uid}.service"
    check(intent["invocation"] == uid and intent["unit"] == unit and intent["run"] == profile["run"]
          and intent["boot"] == profile["boot"] and intent["revision"] == "stage4-v1"
          and intent["service"] == ["example.test", "lab", "fixtures", case], "wrong intent")
    spec = (path / "bundle/config.json").read_bytes()
    check(hashlib.sha256(spec).hexdigest() == intent["config"] and
          hashlib.sha256((path / "bundle/rootfs/fixture").read_bytes()).hexdigest() == profile["fixture"],
          "bundle drift")
    launcher = record(path / "launcher")
    check(launcher["boot"] == intent["boot"] and launcher["invocation"] == uid, "launcher identity")
    return dict(invocation=uid, manager=token(launcher["manager"]), boot=profile["boot"])


def verify(path, profile, case):
    key = identity(path, profile, case)
    unit = f"skifflet-{path.name}.service"
    trace(path, "setup", unit, case)
    result = record(path / "result")
    status = tuple(result.pop(k) for k in ("result", "kind", "status"))
    check(result == dict(**key, writer=f"0::/skifflet.slice/{unit}/.control"), "wrong result writer")
    check(not any((path / "runtime").iterdir()), "runtime leak")
    rows = load(path / "journal")
    if case in REJECT:
        check(record(path / "rejected") == dict(**key, reason=REJECT[case]), "wrong admission failure")
        check(not rows and not any((path / k).exists() for k in ("created", "start", "handoff", "instance")),
              "unexpected creation")
        return outcome(case, status, None, None)
    child = record(path / "created")
    check(child == record(path / "handoff") == record(path / "start") and
          child == dict(**key, pid=child["pid"], start=child["start"]), "creation drift")
    binding = load(path / "instance")
    check(binding["instance"] == load(path / "intent")["reserved_instance"] and binding["child"] == child,
          "instance mismatch")
    final = load(path / "counters")
    check(fields(final["identity"]) == key, "counter ownership")
    check(load(path / "observed")["MainPID"] == child["pid"] and
          load(path / "checked")["child"]["start"] == child["start"], "PID drift")
    if case != "neighbor":
        check(sorted(line for _, line in rows) == [f"stage4 err {MARKER[case]}", f"stage4 out {MARKER[case]}"],
              "missing marker")
    if case != "memory":
        stop = record(path / "stop")
        check(stop.pop("disposition") == ("ignored" if case == "pids" else "caught")
              and int(stop.pop("wait_samples")) >= 0 and stop == child, "wrong stop")
    trace(path, "cleanup", unit, case)
    check(load(path / "cleanup") == ["deleted", "absent"], "non-idempotent cleanup")
    return outcome(case, status, counters(load(path / "baseline")), counters(final))


def previous_boot(old, current, result):
    check(old != current and bool(old) and bool(current), "boot did not change")
    if result is None:
        return dict(state="interrupted", exit=None, replace=False)
    check(result["boot"] == old and result["status"] and result["kind"], "stale or incomplete result")
    return dict(state="completed", exit=[result[k] for k in ("result", "kind", "status")], replace=False)


def audit(run):
    profile = load(REPORTS / token(run))
    rounds = profile["rounds"]
    check(profile["run"] == run and profile["mode"] in ("smoke", "series") and
          len(rounds) == (1 if profile["mode"] == "smoke" else 5), "invalid plan")
    seen = set()
    output = []
    for n, group in enumerate(rounds, 1):
        check(set(group) == set(CASES) | {"neighbor"}, "missing trial")
        windows = []
        neighbor = BASE / token(group["neighbor"])
        for case in (*CASES, "neighbor"):
            path = BASE / token(group[case])
            delta = verify(path, profile, case)
            for uid in [path.name, record(path / "launcher")["manager"], load(path / "intent")["reserved_instance"]]:
                check(token(uid) not in seen, "identity reuse")
                seen.add(uid)
            if case != "neighbor":
                proof = load(path / "proof")
                check(proof["before"] == proof["after"] == record(neighbor / "created"), "neighbor replaced")
                check(proof["stop_us"] <= 10_000_000 and proof["peak_tasks"] == (32 if case == "pids" else 0),
                      "teardown bound or PID occupancy")
                windows.append(proof["window"])
                output.append((n, case, delta.get("cpu", 0), delta.get("pids", 0),
                               delta.get("oom", 0), delta.get("kills", 0)))
        streams(load(neighbor / "journal"), windows)
    return output


if __name__ == "__main__":
    verified = audit(sys.argv[1])
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(["round", "case", "throttled_periods", "pid_denials", "oom_events", "oom_kills"])
    writer.writerows(verified)
