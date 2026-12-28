"""Offline audit of the fixed Stage 8 artifacts. No service control."""

import csv
import json
from pathlib import Path

CASES = (
    "exit0",
    "retry",
    "claimed",
    "unclaimed",
    "cancel",
    "slow-direct",
    "slow-observed",
    "lost",
    "expiry",
    "exit42",
    "badexec",
    "fast-direct",
    "fast-observed",
    "armfail",
    "race",
)


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def verify(path):
    def data(name):
        return json.loads((path / name).read_text())

    def fields(name):
        pairs = [s.split("=", 1) for s in (path / name).read_text().splitlines()]
        require(len(dict(pairs)) == len(pairs), "duplicate evidence")
        return dict(pairs)

    intent, final = data("intent"), data("final")
    case = intent["case"]
    require(case in (*CASES, "replacement"), "unsupported case")
    identity = fields("created")
    token, manager = identity["invocation"], identity["manager"]
    require(
        path.name == token == intent["invocation"] and identity["boot"] == intent["boot"], "identity"
    )
    for name in ("launcher", "result"):
        require(all(fields(name)[k] == identity[k] for k in ("boot", "manager", "invocation")), name)
    result = fields("result")
    actual = (result["result"], result["kind"], result["status"])
    require(result["writer"] == f"0::/skifflet.slice/skifflet-{token}.service/.control", "writer")
    require(final["empty"] and not any((path / "runtime").iterdir()), "cleanup")
    require(
        intent["begin"]
        < data("checked")["at"]
        < data("collected")["at"]
        <= final["end"]
        <= intent["begin"] + 18_000_000,
        "safety budget",
    )
    require(data("oci")["pid"] == int(identity["pid"]) and data("oci")["status"] == "created", "OCI")
    release = case not in ("cancel", "unclaimed", "armfail")
    sent = release and case not in ("claimed", "retry")
    require(not (path / "emergency").exists(), "external safety stop")
    refused = case == "expiry" or (case == "race" and final["gate"][2] == 1)
    passed = sent and not refused
    executed = passed and case != "badexec"
    require(final["markers"] == (["stage1 err 1", "stage1 out 1"] if executed else []), "streams")
    require((path / "start").exists() == sent, "start intent")
    if sent:
        require(fields("start") == identity, "start identity")
    require(final["gate"][1:] == [int(sent), int(refused)], "executor arrival or refusal")
    if case != "cancel":
        require(final["gate"][0] == (1 if passed else 0 if case == "armfail" else 2), "gate")
    action, late, winner = "none", 0, "none"
    if case == "armfail":
        require(
            not any(
                (path / item).exists()
                for item in ("handoff", "observed", "decision", "timeout", "armed")
            ),
            "unarmed handoff",
        )
    else:
        require(fields("handoff") == identity, "handoff")
        observed = data("observed")
        require(
            observed["manager"]["InvocationID"] == manager
            and observed["manager"]["MainPID"] == identity["pid"],
            "manager",
        )
        for key in ("decision", "armed", "timeout"):
            require(identity.items() <= fields(key).items(), key)
        winner = fields("decision")["winner"]
        require(winner == ("release" if release else "cancel"), "winner")
        deadline = int(fields("armed")["deadline"])
        timer = fields("timeout")
        action = timer["action"]
        late = int(timer["check"]) - deadline
        require(observed["at"] < deadline and 0 <= late < 2_000_000, "deadline")
        require(timer["helper"] != manager and fields("armed")["timer"] == f"s8d{token}.timer", "timer")
        if case in ("claimed", "unclaimed", "retry"):
            require(data("offline")["at"] < deadline and action == "stop", "orphan")
            require(data("collected")["at"] <= deadline + 4_000_000, "late teardown")
        elif refused:
            require(action == "refused", "expiry did not win")
        elif case in ("lost", "replacement"):
            require(
                action == "passed" and data("survived")["at"] >= int(timer["end"]),
                "deadline killed service",
            )
        elif case == "cancel":
            require(action in ("completed", "stopping") and final["gate"][0] in (0, 2), "second stop")
        else:
            require(action in ("completed", "passed"), "late stop")
        if case == "retry":
            first = fields("failed-check")
            require(
                first["helper"] != timer["helper"]
                and deadline <= int(first["check"]) < int(timer["check"]),
                "manager retry",
            )
        if case == "cancel":
            require(fields("cancelled") == fields("refused") == identity, "delayed release")
        if case == "replacement":
            old = path.parent / data("previous")["invocation"]
            before = json.loads((old / "intent").read_text())
            stale = dict(line.split("=", 1) for line in (old / "timeout").read_text().splitlines())
            require(
                before["workload"] == intent["workload"]
                and before["instance"] != intent["instance"]
                and before["case"] == "exit0"
                and before["batch"] == intent["batch"]
                and stale["action"] == "completed"
                and data("executing")["at"] < int(stale["check"]) <= data("survived")["at"],
                "stale timer",
            )
    if case.endswith(("-direct", "-observed")) or case in ("lost", "replacement"):
        for name in ("executing", "survived") if case in ("lost", "replacement") else ("executing",):
            evidence = data(name)
            require(
                evidence["start"] == identity["start"]
                and evidence["manager"] == data("observed")["manager"]
                and evidence["handler"] == (not case.startswith("slow-")),
                "handler",
            )
        require(data("requested")["at"] >= data("executing")["at"], "stop timing")
        if case.endswith("-observed"):
            observer = fields("stop")
            require(
                identity.items() <= observer.items()
                and observer["disposition"] == "caught"
                and (int(observer["wait_samples"]) > 0) == case.startswith("slow-"),
                "observer",
            )
        else:
            require(not (path / "stop").exists(), "unexpected observer")
    expected = ("success", "exited", "0")
    if case in ("cancel", "claimed", "unclaimed", "retry", "slow-direct"):
        expected = ("timeout", "killed", "KILL")
    if case in ("expiry", "badexec", "exit42", "armfail"):
        expected = (
            "exit-code",
            "exited",
            dict(expiry="125", badexec="126", exit42="42", armfail="1")[case],
        )
    if refused:
        expected = ("exit-code", "exited", "125")
    require(actual == expected, (case, actual, expected))
    return dict(
        case=case,
        winner=winner,
        entered=int(sent),
        gate=final["gate"][0],
        action=action,
        result=actual[0],
        kind=actual[1],
        status=actual[2],
        streams=len(final["markers"]),
        late_us=late if action != "none" else "",
        elapsed_us=final["end"] - intent["begin"],
    )


def write_csv(rows, out):
    writer = csv.DictWriter(out, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
