"""Check the two bookend catalogs and bracketed GETs from a private trial."""

import argparse
import json
import sys


def check(condition, message):
    if not condition:
        raise ValueError(message)


def audit(records, node, replace):
    peer = "B" if node == "A" else "A"
    start, *rows, end = records
    check(start["eligible"] == end["eligible"] == ["A", "B"], "missing member")
    for host in (node, peer):
        before, after = (doc["sources"][host] for doc in (start, end))
        check(before["instance"] and after["instance"], "missing instance")
        check(before["revision"] == after["revision"], "application changed")
        changed = before["instance"] != after["instance"]
        check(changed == (host == node and replace), "unexpected instance change")
    for row in rows:
        check(row.get("status", row.get("code")) == 200, "failed GET")
        check(row["served"] in (node, peer), "unknown responder")
        check(peer in row["eligible"] and peer in row["still"], "peer lost")
    alone = [
        i for i, row in enumerate(rows)
        if row["eligible"] == row["still"] == peer
    ]
    check(len(alone) >= 4, "insufficient peer-only samples")
    check(all(rows[i]["served"] == peer for i in alone), "withdrawn route served")
    check(any(rows[i]["state"] == "expired" for i in alone), "no expiry")
    check(any(rows[i]["state"] == "ready" for i in alone), "no admission gate")
    check(len(rows) - alone[-1] > 8, "short recovery")
    last = "".join(r["served"] for r in rows[-8:])
    check(last in ("ABABABAB", "BABABABA"), "alternation missing")
    return {"target": node, "replacement": replace, "successful": len(rows),
            "peer_only": len(alone), "last_eight": last}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("node", choices=("A", "B"))
    parser.add_argument("--replacement", action="store_true")
    args = parser.parse_args()
    records = [json.loads(line) for line in sys.stdin]
    if records and "target" in records[-1]:
        records.pop()
    print(json.dumps(audit(records, args.node, args.replacement)))
