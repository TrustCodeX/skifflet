"""One-way Stage 6 inventory. Read bounded full snapshots from stdin, never the ledger."""
import argparse
import errno
import json
import os
import re
import sys

LIMIT = 4096
SCOPE = ("example.test", "lab", "fixtures")
# Fixed operator declarations. Only an exact Service and revision match is authoritative.
JOB = (*SCOPE, "exit42", "stage1-v1")
PROVIDER = (*SCOPE, "idle", "stage5-v1")
CLIENT = (*SCOPE, "consumer", "owner-v1")
DECLARATIONS = {
    JOB: {"provides": [], "uses": []},
    PROVIDER: {"provides": [{"name": "status", "type": "request", "protocol": "https"}], "uses": []},
    CLIENT: {"provides": [], "uses": [
        {"operation": "check", "target": list(PROVIDER[:4]), "interface": "status",
         "criticality": "optional", "on_unavailable": "skip_check"}
    ]},
}


def require(ok):
    if not ok:
        raise ValueError("invalid local observation")


def identifier(value):
    require(isinstance(value, str) and re.fullmatch("[a-f0-9]{32}", value))
    return value


def spelling(value):
    require(isinstance(value, str) and re.fullmatch("[a-z][a-z0-9-]{0,31}", value))
    return value


def project(frame):
    require(type(frame) is dict and frame.keys() == {"version", "sequence", "as_of_ns", "attempts"})
    require(type(frame["version"]) is int and frame["version"] == 1)
    for name in ("sequence", "as_of_ns"):
        require(type(frame[name]) is int and 0 < frame[name] < 2**63)
    require(type(frame["attempts"]) is list and len(frame["attempts"]) <= 5)
    groups = {key: [] for key in DECLARATIONS}
    seen, instances, live = set(), set(), set()
    for row in frame["attempts"]:
        require(type(row) is dict and row.keys() == {
            "service", "revision", "workload", "invocation", "instance", "state", "exit_code"})
        service = row["service"]
        require(type(service) is list and len(service) == 4 and tuple(service[:3]) == SCOPE)
        key = (*SCOPE, spelling(service[3]), spelling(row["revision"]))
        invocation = identifier(row["invocation"])
        require(invocation not in seen)
        seen.add(invocation)
        workload = identifier(row["workload"])
        instance = row["instance"]
        state, code = row["state"], row["exit_code"]
        require(state in ("creation_failed", "running", "exited"))
        if state == "creation_failed":
            require(instance is None and code is None)
        else:
            require(identifier(instance) not in instances)
            instances.add(instance)
            if state == "running":
                require(code is None and workload not in live)
                live.add(workload)
            else:
                require(type(code) is int and 0 <= code <= 255)
        groups.setdefault(key, []).append(dict(workload=workload, invocation=invocation,
                                               instance=instance, state=state, exit_code=code))
    services = []
    for key, attempts in sorted(groups.items()):
        services.append(dict(service=list(key[:4]), revision=key[4], contract=DECLARATIONS.get(key),
                             attempts=attempts, endpoints=[], readiness="unknown", drain="unknown"))
    return dict(version=1, sequence=frame["sequence"], as_of_ns=frame["as_of_ns"],
                coverage="local-trial-snapshot", traffic="unobserved", services=services)


def unique(pairs):
    data = dict(pairs)
    require(len(data) == len(pairs))
    return data


def snapshots(stream):
    last = 0
    while line := stream.readline(LIMIT + 1):
        require(len(line) <= LIMIT and line.endswith(b"\n"))
        view = project(json.loads(line, object_pairs_hook=unique))
        require(view["sequence"] > last)
        last = view["sequence"]
        yield view


def table(view):
    yield f"Snapshot {view['sequence']} | local trial only | no observed endpoints"
    for item in view["services"]:
        contract = item["contract"]
        label = "/".join(item["service"]) + "@" + item["revision"]
        yield label + (" (declaration missing)" if contract is None else "")
        if contract:
            for interface in contract["provides"]:
                yield f"  offers {interface['name']} ({interface['protocol']}) | readiness unknown"
            for dep in contract["uses"]:
                yield (f"  {dep['operation']} -> {'/'.join(dep['target'])}.{dep['interface']}"
                       f" | {dep['criticality']} | {dep['on_unavailable']}")
        for attempt in item["attempts"]:
            identity = attempt["instance"] or "no instance"
            code = attempt["exit_code"]
            status = attempt["state"] if code is None else f"exited {code}"
            yield f"  {identity} | {status}"


def check_isolation():
    import socket
    from pathlib import Path
    status = Path("/proc/self/status").read_text()
    require(os.getuid() != 0 and "NoNewPrivs:\t1\n" in status and "CapBnd:\t0000000000000000\n" in status)
    for path in ("/var/lib/skifflet-stage1", "/var/lib/skifflet-stage6", "/run/systemd/private", "/run/dbus"):
        require(not os.access(path, os.R_OK | os.X_OK))
    for family in (socket.AF_UNIX, socket.AF_INET, socket.AF_INET6):
        try:
            with socket.socket(family):
                raise ValueError("socket permitted")
        except OSError as exc:
            require(exc.errno in (errno.EPERM, errno.EACCES))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--table", action="store_true")
    parser.add_argument("--isolated", action="store_true")
    args = parser.parse_args()
    if args.isolated:
        check_isolation()
    for snapshot in snapshots(sys.stdin.buffer):
        print("\n".join(table(snapshot)) if args.table else json.dumps(snapshot), flush=True)
