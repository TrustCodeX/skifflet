"""Observe one publisher interruption or rolling replacement over loopback."""

import argparse
import http.client
import json
import time

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("node", choices=("A", "B"))
parser.add_argument("--replacement", action="store_true")
args = parser.parse_args()
node = args.node
peer = "B" if node == "A" else "A"


def get(path):
    c = http.client.HTTPConnection("127.0.0.1", 18081, timeout=7)
    try:
        c.request("GET", path)
        reply = c.getresponse()
        return reply.status, json.loads(reply.read())
    finally:
        c.close()


def catalog():
    code, body = get("/catalog")
    assert code == 200
    return body


start = catalog()
assert start["eligible"] == ["A", "B"]
print(json.dumps(start), flush=True)
rows = []
seen = False
restored = 0
until = time.monotonic() + (300 if args.replacement else 130)
while time.monotonic() < until:
    begin = time.monotonic()
    try:
        prior = catalog()
        status, obj = get("/pulse")
        after = catalog()
        observation = prior["sources"][node]
        row = {
            "ts": time.time(),
            "status": status,
            "served": obj.get("node"),
            "elapsed": round((time.monotonic() - begin) * 1000, 2),
            "state": observation["membership"],
            "instance": observation["instance"],
            "eligible": "".join(prior["eligible"]),
            "still": "".join(after["eligible"]),
        }
        if observation["membership"] == "expired":
            seen = True
        if seen and prior["eligible"] == after["eligible"] == ["A", "B"]:
            restored += 1
        else:
            restored = 0
    except (
        OSError,
        ValueError,
        KeyError,
        http.client.HTTPException,
        AssertionError,
    ) as exc:
        row = {"ts": time.time(), "status": 0, "error": type(exc).__name__}
    rows.append(row)
    print(json.dumps(row), flush=True)
    if restored == 12:
        break
    time.sleep(max(0.02, 0.5 - time.monotonic() + begin))
end = catalog()
print(json.dumps(end))
expired = [
    r
    for r in rows
    if r.get("state") == "expired" and r.get("eligible") == r.get("still") == peer
]
summary = {
    "target": node,
    "total": len(rows),
    "ok": sum(r["status"] == 200 for r in rows),
    "expired": len(expired),
    "peer": sum(r.get("served") == peer for r in expired),
    "readmitting": sum(
        r.get("state") == "ready" and r.get("eligible") == peer for r in rows
    ),
    "restored": "".join(r.get("served", "-") for r in rows[-8:]),
    "same": end["sources"] == start["sources"],
}
print(json.dumps(summary))
assert (
    summary["total"] == summary["ok"]
    and summary["expired"] >= 10
    and summary["peer"] == summary["expired"]
)
assert (
    end["sources"][peer] == start["sources"][peer]
    and (end["sources"][node]["instance"] != start["sources"][node]["instance"]) == args.replacement
    and summary["same"] == (not args.replacement)
    and summary["readmitting"] > 0
    and summary["restored"] in ("ABABABAB", "BABABABA")
)
