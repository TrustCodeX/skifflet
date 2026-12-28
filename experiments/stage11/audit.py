"""Replay sealed predictions and independently check every new order and path."""

import csv
import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from fixture import CALLERS, HOSTS, PROVIDERS, check
from forecast import CASES, forecast

PHASES = ("before", "during", "restored")


def scan_nonces(data, seen):
    if isinstance(data, dict):
        if "status" in data:
            nonce = data["nonce"]
            check(len(nonce) == 24 and nonce not in seen, "duplicate request")
            seen.add(nonce)
        for child in data.values():
            scan_nonces(child, seen)
    elif isinstance(data, list):
        for child in data:
            scan_nonces(child, seen)


def verify_reply(reply, ids, h):
    check((reply["host"], reply["instance"]) == (h, ids[h]), "measurement identity")


def observe(order, ids, h, relay, drained):
    verify_reply(order, ids, h)
    check(
        order["status"] == "checked" and set(order["paths"]) == set(PROVIDERS), "order"
    )
    successful = []
    for t in PROVIDERS:
        reply = order["paths"][t]
        via = relay and h == "A" and t == "C"
        verify_reply(reply, ids, "B" if via else t)
        if drained and (t == "B" or via):
            check(
                reply["status"] == "drained" and "upstream" not in reply,
                "ineffective drain",
            )
            continue
        if via:
            upstream = reply["upstream"]
            verify_reply(upstream, ids, t)
            check(reply["status"] == upstream["status"], "relay mismatch")
        else:
            check("upstream" not in reply, "unexpected relay")
        check(
            reply["status"] == ("denied" if h == "D" and t == "C" else "charged"),
            "unexpected policy result",
        )
        if reply["status"] == "charged":
            successful.append(t)
    check(order["placed"] is bool(successful), "order result")
    return "".join(successful) or "-"


def compare(side, actual):
    (dep,) = side["dependencies"]
    paths = {c["identity"]["host"]: c["state"] for c in dep["candidates"]}
    check(set(paths) == set(PROVIDERS) and dep["state"] == side["state"], "coverage")
    for target, state in paths.items():
        check(
            state == "unknown"
            or state == ("eligible" if target in actual else "excluded"),
            "candidate mismatch",
        )
    if side["state"] != "unknown":
        check(
            side["state"] == ("blocked" if actual == "-" else "available"),
            "outcome mismatch",
        )


def check_evidence(data):
    pairs = [
        (event["result"]["host"], target)
        for event in data["evidence"]
        for target in event["result"]["paths"]
    ]
    check(
        sorted(pairs) == [(h, t) for h in CALLERS for t in PROVIDERS],
        "incomplete path probes",
    )


def verify(folder, seen):
    def read(name):
        data = json.loads((folder / name).read_text())
        scan_nonces(data, seen)
        return data

    case = folder.name
    mode = "gateway" if case == "gateway" else "direct"
    sample = read("sample")
    check(sample["mode"] == ("stale" if case == "stale" else mode), "wrong scenario")
    check_evidence(sample)
    inventory = read("inventory") if case == "replacement" else None
    if inventory:
        check(
            inventory["now"] - min(e["at"] for e in sample["evidence"]) < 20,
            "replacement confounded by expiry",
        )
        old = sample["reports"][2]["frame"]
        new = inventory["reports"][2]["frame"]
        check(
            old["invocation"] != new["invocation"]
            and old["instance"] != new["instance"]
            and new["generation"] > old["generation"],
            "expected a new invocation",
        )
    frozen = (folder / "forecast").read_bytes()
    check(hashlib.sha256(frozen).hexdigest() == (folder / "sha256").read_text(), "seal")
    answers = json.loads(frozen)
    check(
        json.loads(json.dumps(forecast(sample, inventory))) == answers,
        "forecast changed",
    )
    start = inventory or sample
    frames = {r["principal"]: r["frame"] for r in start["reports"]}
    ids = {h: f["instance"] for h, f in frames.items()}
    check(len(set(ids.values())) == len(HOSTS), "distinct instances")
    at = start["now"]
    outcomes = {h: [] for h in CALLERS}
    for phase in PHASES:
        data = read(phase)
        check(
            data["mode"] == mode and data["at"] > at and len(data["rounds"]) == 3,
            "measurement order",
        )
        at = data["at"]
        for trial in data["rounds"]:
            check(set(trial) == set(CALLERS), "missing orders")
        for h in CALLERS:
            values = {
                observe(trial[h], ids, h, mode == "gateway", phase == "during")
                for trial in data["rounds"]
            }
            check(len(values) == 1, "unstable results")
            actual = values.pop()
            compare(answers[h]["after" if phase == "during" else "before"], actual)
            outcomes[h].append(actual)
    final = read("recheck")
    check(
        final["mode"] == mode and final["reports"][0]["received"] > at, "recheck order"
    )
    check_evidence(final)
    again = forecast(final)
    for r in final["reports"]:
        f = r["frame"]
        old = frames[f["host"]]
        check(
            f["sequence"] == old["sequence"] + 1
            and f["observed_ns"] > old["observed_ns"]
            and all(
                f[k] == v
                for k, v in old.items()
                if k not in ("sequence", "observed_ns")
            ),
            "topology changed",
        )
    rows = []
    for h in CALLERS:
        before, during, restored = outcomes[h]
        check(before == restored, "restoration")
        compare(again[h]["before"], restored)
        compare(again[h]["after"], during)
        after = answers[h]["after"]
        c = next(
            c
            for c in after["dependencies"][0]["candidates"]
            if c["identity"]["host"] == "C"
        )
        if case == "replacement" or (case == "stale" and h == "E"):
            reason = (
                "no matching observation"
                if case == "replacement"
                else "evidence expired"
            )
            check(
                after["state"] == "unknown" and c["reason"].startswith(reason),
                "false certainty",
            )
            verdict = "abstained"
        else:
            check(after["state"] != "unknown", "unexplained uncertainty")
            verdict = "matched"
        check(again[h]["after"]["state"] != "unknown", "missing fresh confirmation")
        if verdict == "matched":
            check(
                answers[h]["impact"]
                == ("blocked" if during == "-" else "reduced redundancy"),
                "impact label",
            )
        rows.append([case, h, answers[h]["impact"], before, during, restored, verdict])
    return rows


def main():
    seen = set()
    rows = [row for case in CASES for row in verify(Path(sys.argv[1]) / case, seen)]
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(
        ["case", "caller", "forecast", "before", "during", "restored", "verdict"]
    )
    writer.writerows(rows)


if __name__ == "__main__":
    main()
