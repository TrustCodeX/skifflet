"""Timed reads and a separate, offline verifier for ADR 0089."""

import concurrent.futures
import http.client
import json
import time

from relay import require


def read(port, path):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=4)
    try:
        conn.request("GET", path)
        res = conn.getresponse()
        return res.status, json.loads(res.read(8192))
    finally:
        conn.close()


def sample(port, clock):
    start = clock()
    code, data = read(port, "/site")
    latency = clock() - start
    status, s = read(port, "/status")
    require(status == 200, "no status")
    nodes = s["nodes"]
    eligible = {
        k: v["instance"] for k, v in nodes.items() if v["eligible"] and v["streak"] == 2
    }
    return {
        "start": start,
        "end": clock(),
        "latency": latency,
        "code": code,
        "data": data,
        "eligible": eligible,
        "retries": s["retries"],
        "unavailable": s["unavailable"],
        "served": {k: v["requests"] for k, v in nodes.items()},
    }


def healthy(rows, owners):
    return (
        len(rows) >= 4
        and all(
            r["eligible"] == owners
            and r["code"] == 200
            and r["data"]["instance"] == owners[r["data"]["node"]]
            for r in rows[-4:]
        )
        and {r["data"]["node"] for r in rows[-4:]} == {"A", "B"}
    )


def exercise(port, peers, control, record):
    """control waits for verified off or start. It never receives a route."""
    begin = time.monotonic()

    def clock():
        return time.monotonic() - begin

    rows = []
    events = []
    initial = {n: p.first for n, p in peers.items()}
    owners = {n: i["instance"] for n, i in initial.items()}
    require(
        len(set(owners.values())) == 2
        and len({i["engine"] for i in initial.values()}) == 2,
        "placements",
    )
    require(len({i["revision"] for i in initial.values()}) == 1, "revision")
    record({"initial": initial})

    def tick():
        if rows:
            time.sleep(max(0, rows[-1]["start"] + 1 - clock()))
        try:
            row = sample(port, clock)
        except Exception as exc:
            record({"failed_at": clock(), "error": type(exc).__name__})
            raise
        rows.append(row)
        record(row)
        require(row["code"] == 200 and row["data"]["body"] == "a-static", "read failed")
        return row

    def event(node, action, at=None):
        entry = {"node": node, "action": action, "at": clock() if at is None else at}
        events.append(entry)
        record(entry)

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as worker:

        def change(n, action, confirmation):
            event(n, action)

            def confirmed():
                control(n, action)
                return clock()

            future = worker.submit(confirmed)
            while not future.done():
                tick()
            event(n, confirmation, future.result())

        for n in "AB":
            baseline = len(rows)
            for _ in range(10):
                tick()
                if healthy(rows[baseline:], owners):
                    break
            require(healthy(rows[baseline:], owners), "both owners required before cut")
            change(n, "cut", "off")
            off = events[-1]["at"]
            survivor = {k: v for k, v in owners.items() if k != n}
            first = None
            while True:
                row = tick()
                if first is None:
                    require(row["end"] - off <= 15, "late withdrawal")
                    if row["eligible"] == survivor:
                        first = row["end"]
                else:
                    require(row["eligible"] == survivor, "survivor lost")
                    if row["start"] - first >= 31:
                        break
            change(n, "return", "starting")
            deadline = events[-2]["at"] + 120
            while True:
                row = tick()
                current = peers[n].current
                require(row["end"] <= deadline + 5, "late recovery")
                if current != initial[n]:
                    owners[n] = current["instance"]
                    if healthy(rows, owners):
                        break
            event(n, "balanced")
    final = {n: p.current for n, p in peers.items()}
    record({"final": final})
    return audit(initial, rows, events, final)


def audit(initial, rows, events, final):
    require(len(events) == 10 and rows, "incomplete trace")
    for key in ("boot", "invocation", "instance"):
        require(
            len({state[n][key] for state in (initial, final) for n in "AB"}) == 4,
            "reused owner",
        )
    require(
        all(state[n]["node"] == n for state in (initial, final) for n in "AB"),
        "assignment",
    )
    for key in ("boot", "engine", "instance", "invocation", "run"):
        require(initial["A"][key] != initial["B"][key], "shared " + key)
    require(initial["A"]["revision"] == initial["B"]["revision"], "mixed deployment")
    owners = {k: v["instance"] for k, v in initial.items()}
    counts = {"A": 0, "B": 0}
    prev = None
    retries = 0
    for r in rows:
        require(0 <= r["latency"] <= r["end"] - r["start"] <= 4, "timing")
        if prev:
            require(prev["end"] <= r["start"] <= prev["start"] + 3, "gap")
        prev = r
        d = r["data"]
        require(
            r["code"] == 200 and not r["unavailable"] and d["body"] == "a-static",
            "bad read",
        )
        counts[d["node"]] += 1
        require(
            counts == r["served"] and retries <= r["retries"] <= retries + 1,
            "accounting",
        )
        retries = r["retries"]
    results = []
    lower = -1
    for i, n in enumerate("AB"):
        before, after = initial[n], final[n]
        for key in ("engine", "run", "revision", "generation", "node"):
            require(before[key] == after[key], "drift")
        for key in ("boot", "invocation", "instance"):
            require(before[key] != after[key], "stale")
        group = events[5 * i : 5 * i + 5]
        require(
            [(e["node"], e["action"]) for e in group]
            == [(n, a) for a in ("cut", "off", "return", "starting", "balanced")],
            "sequence",
        )
        cut, off, restart, starting, end = [e["at"] for e in group]
        require(lower < cut < off < restart < starting < end, "order")
        phase = [r for r in rows if lower <= r["start"] < end]
        require(healthy([r for r in phase if r["end"] <= cut], owners), "precondition")
        survivor = {k: v for k, v in owners.items() if k != n}
        single = [r for r in phase if off <= r["start"] < restart]
        require(
            single and all(r["data"]["node"] in survivor for r in single),
            "stopped responder",
        )
        removed = next((r["end"] for r in single if r["eligible"] == survivor), None)
        require(removed is not None and removed - off <= 15, "withdrawal")
        stable = [r for r in single if r["end"] >= removed]
        require(
            len(stable) >= 30
            and stable[-1]["start"] - stable[0]["end"] >= 30
            and all(r["eligible"] == survivor for r in stable),
            "survivor window",
        )
        for r in phase:
            require(
                all(r["eligible"].get(k) == v for k, v in survivor.items()),
                "survivor disappeared",
            )
            if removed < r["start"] < restart:
                require(r["eligible"] == survivor, "premature return")
            d = r["data"]
            if r["start"] >= restart:
                owners[n] = after["instance"]
            require(d["instance"] == owners[d["node"]], "unexpected owner")
            require(
                all(owners[k] == v for k, v in r["eligible"].items()),
                "wrong eligible owner",
            )
        returned = [
            r for r in phase if r["start"] >= starting and r["eligible"] == owners
        ]
        require(
            returned and returned[0]["end"] - restart <= 120 and healthy(phase, owners),
            "readmission",
        )
        results.append(
            {
                "lost": n,
                "withdrawal": removed - off,
                "stable": len(stable),
                "duration": stable[-1]["start"] - stable[0]["end"],
                "readmission": returned[0]["end"] - restart,
            }
        )
        lower = end
    require(rows[-1]["end"] <= lower, "unscoped tail")
    return {
        "served": counts,
        "retries": retries,
        "cuts": results,
        "maximum_ms": 1000 * max(r["latency"] for r in rows),
    }
