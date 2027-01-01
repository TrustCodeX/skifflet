"""Observe a bounded relay interruption through the existing Rust listener."""
import argparse
import http.client
import json
import time


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def get(path):
    conn = http.client.HTTPConnection("127.0.0.1", 18081, timeout=8)
    try:
        conn.request("GET", path)
        response = conn.getresponse()
        require(response.status == 200, f"unexpected HTTP {response.status}")
        return json.loads(response.read(16384))
    finally:
        conn.close()


def audit(target, start, rows, end):
    peer = "B" if target == "A" else "A"
    for host in (target, peer):
        before, after = start["nodes"][host], end["nodes"][host]
        require(before["eligible"] and after["eligible"] and after["streak"] == 2, "probe gate")
        for key in ("instance", "revision"):
            require(before[key] and before[key] == after[key], "workload changed")
        require(after["down_events"] - before["down_events"] == int(host == target),
                "unexpected number of transitions")
    require(start["unavailable"] == end["unavailable"], "gateway reported a 503")
    require(all(r["code"] == 200 and r["served"] in ("A", "B") for r in rows), "failed read")
    require(all(peer in r["before"] and peer in r["after"] for r in rows), "lost peer")
    alone = [i for i, r in enumerate(rows) if r["before"] == r["after"] == peer]
    require(len(alone) >= 10, "insufficient withdrawal evidence")
    require(all(rows[i]["served"] == peer for i in alone), "wrong route")
    require(any(rows[i]["membership"] == "unavailable" for i in alone), "no relay loss")
    require(any(rows[i]["membership"] == "ready" for i in alone), "missing readmission gate")
    require(len(rows) - alone[-1] > 8, "short recovery")
    last = "".join(r["served"] for r in rows[-8:])
    require(last in ("ABABABAB", "BABABABA"), "alternation missing")
    retries = end["retries"] - start["retries"]
    require(0 <= retries <= 1, "unexpected retry count")
    return dict(target=target, successful=len(rows), peer_only=len(alone),
                retries=retries, unavailable=0, last_eight=last)


def run(target):
    peer = "B" if target == "A" else "A"
    start = get("/status")
    require(all(v["eligible"] for v in start["nodes"].values()), "not ready")
    print(json.dumps(start), flush=True)
    rows, lost, restored = [], False, 0
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        t = time.monotonic()
        try:
            a = get("/catalog")
            body = get("/pulse")
            b = get("/catalog")
            row = dict(ts=time.time(), code=200, served=body["node"],
                       before="".join(a["eligible"]), after="".join(b["eligible"]),
                       membership=a["sources"][target]["membership"])
            lost |= row["before"] == row["after"] == peer
            restored = restored + 1 if lost and row["before"] == row["after"] == "AB" else 0
        except (OSError, ValueError, KeyError, http.client.HTTPException) as error:
            row = dict(ts=time.time(), code=0, error=type(error).__name__)
            restored = 0
        print(json.dumps(row), flush=True)
        rows.append(row)
        if restored >= 12:
            break
        time.sleep(max(.02, .5 - (time.monotonic() - t)))
    end = get("/status")
    print(json.dumps(end), flush=True)
    print(json.dumps(audit(target, start, rows, end)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", choices=("A", "B"))
    run(parser.parse_args().target)
