"""Reconstruct a series from private records and export only whitelisted measurements."""

import argparse
import hashlib
import json
import re
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from audit import CASES, require, verify, write_csv


def read(path):
    return json.loads(path.read_text())


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def fields(path):
    return dict(s.split("=", 1) for s in path.read_text().splitlines())


def unique(seen, key):
    require(re.fullmatch("[0-9a-f]{32}", key) and key not in seen, "invalid or reused ID")
    seen.add(key)


def check_binding(path, intent, profile):
    created = fields(path / "created")
    token = created["invocation"]
    manager = created["manager"]
    require(
        intent["boot"] == profile["boot"] and intent["revision"] == profile["revision"], "input drift"
    )
    require(intent["fixture"] == profile["fixture"] == digest(path / "bundle/rootfs/fixture"), "payload")
    config = path / "bundle/config.json"
    require(digest(config) == intent["config"], "config digest")
    mode = {
        "race": "exit0",
        "exit0": "exit0",
        "exit42": "exit42",
        "slow-direct": "force",
        "slow-observed": "force",
    }.get(intent["case"], "term")
    # Reverse the two substitutions and check the exact original template.
    rendered = config.read_text()
    unrendered = rendered.replace(token, "@ID@").replace(f'"/fixture", "{mode}"', '"/fixture", "@MODE@"')
    require(hashlib.sha256(unrendered.encode()).hexdigest() == profile["template"], "bundle policy")
    check = read(path / "checked")
    child = check["child"]
    require(
        check["manager"]["InvocationID"] == manager
        and child["ppid"] == 1
        and child["start"] == created["start"]
        and child["pid"] == int(created["pid"]),
        "process drift",
    )
    require(check["manager"]["MainPID"] == fields(path / "launcher")["pid"], "launcher")
    require(
        check["manager"]["ActiveState"] == "activating" and check["manager"]["NotifyAccess"] == "main",
        "pre-handoff",
    )
    raw = (path / "gate").read_bytes()
    require(
        len(raw) == 4096 and list(struct.unpack("=III", raw[:12])) == read(path / "final")["gate"],
        "gate history",
    )
    if intent["case"] == "armfail":
        return
    observed = read(path / "observed")
    after = observed["manager"]
    require(
        after["ActiveState"] == "active"
        and after["NotifyAccess"] == "none"
        and after["ControlGroup"] == f"/skifflet.slice/skifflet-{token}.service",
        "handoff",
    )
    deadline = int(fields(path / "armed")["deadline"])
    decision = int(fields(path / "decision")["at"])
    timeout = fields(path / "timeout")
    require(int(timeout["check"]) <= int(timeout["end"]) <= read(path / "final")["end"], "checker time")
    require(check["at"] < observed["at"] < deadline, "arming order")
    case = intent["case"]
    if case == "cancel":
        require(
            check["at"] <= decision <= observed["at"] <= read(path / "requested")["at"], "cancel order"
        )
    elif case == "unclaimed":
        require(deadline <= decision, "premature cancellation")
    else:
        require(observed["at"] <= decision < deadline, "late release")
    if case in ("claimed", "retry", "unclaimed"):
        require(read(path / "offline")["pid"] == child["pid"], "different waiting process")
    if case in ("lost", "replacement"):
        require(
            read(path / "executing")["at"]
            < deadline
            < read(path / "survived")["at"]
            <= read(path / "requested")["at"],
            "survival order",
        )
    if case == "race":
        require(struct.unpack_from("=I", raw, 12)[0] == 1, "missing gate contention")


def reconstruct(root, batch, revision, rounds=100):
    require(
        re.fullmatch("[0-9a-f]{32}", batch) and re.fullmatch("[0-9a-f]{64}", revision),
        "invalid selector",
    )
    profile = read(root / f"{batch}.json")
    require(
        profile["revision"] == revision
        and 1 <= profile["jobs"] <= 8
        and profile["mode"] == ("series" if rounds == 100 else "smoke"),
        "wrong batch profile",
    )
    ordered = ("exit0", "replacement", *CASES[1:])
    seen, instances, managers, workloads = set(), set(), set(), set()
    rows = []
    for index in range(rounds):
        ids = read(root / f"{batch}-{index}.json")
        require(len(ids) == len(ordered), "incomplete round")
        for token, case in zip(ids, ordered, strict=True):
            unique(seen, token)
            path = root / token
            intent = read(path / "intent")
            require(intent["batch"] == batch and intent["case"] == case, "mixed series")
            unique(instances, intent["instance"])
            unique(managers, fields(path / "created")["manager"])
            if case != "armfail":
                unique(managers, fields(path / "timeout")["helper"])
            if case == "retry":
                unique(managers, fields(path / "failed-check")["helper"])
            if case == "replacement":
                require(read(path / "previous")["invocation"] == ids[0], "wrong predecessor")
            else:
                unique(workloads, intent["workload"])
            check_binding(path, intent, profile)
            rows.append(verify(path))
    require(
        seen == {p.parent.name for p in root.glob("*/intent") if read(p)["batch"] == batch},
        "unindexed attempt",
    )
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("batch")
    parser.add_argument("revision")
    parser.add_argument("--smoke", action="store_true")
    args = parser.parse_args()
    write_csv(reconstruct(args.root, args.batch, args.revision, 1 if args.smoke else 100), sys.stdout)
