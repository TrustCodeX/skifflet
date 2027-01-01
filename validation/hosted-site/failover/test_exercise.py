import hashlib
import json
import unittest
from copy import deepcopy

from exercise import audit
from relay import Peer


def owner(node, epoch):
    token = (node.lower() + str(epoch)) * 16
    return {
        "node": node,
        "engine": node.lower() * 64,
        "boot": token + "0000",
        "instance": token,
        "invocation": token,
        "run": node.lower() * 32,
        "generation": node.lower() * 32,
        "body": "a-static",
        "revision": "e" * 64,
        "binding": hashlib.sha256((token + "-tcp-18080").encode()).hexdigest(),
    }


def fixture():
    start = {n: owner(n, 1) for n in "AB"}
    end = {n: owner(n, 2) for n in "AB"}
    counts = {"A": 0, "B": 0}
    owners = {k: v["instance"] for k, v in start.items()}
    events = []
    rows = []
    for n in "AB":
        t = len(rows)
        for i, action in [
            (3.3, "cut"),
            (4.3, "off"),
            (38.3, "return"),
            (39.3, "starting"),
            (44.3, "balanced"),
        ]:
            events.append({"node": n, "at": t + i, "action": action})
        for i in range(45):
            if i == 5:
                del owners[n]
            if i == 41:
                owners[n] = end[n]["instance"]
            responder = "AB"[i % 2] if len(owners) == 2 else next(iter(owners))
            counts[responder] += 1
            rows.append(
                {
                    "start": t + i,
                    "end": t + i + 0.2,
                    "latency": 0.1,
                    "code": 200,
                    "eligible": owners.copy(),
                    "retries": 0,
                    "unavailable": 0,
                    "served": counts.copy(),
                    "data": {
                        "node": responder,
                        "body": "a-static",
                        "instance": owners[responder],
                    },
                }
            )
    return start, rows, events, end


class Contract(unittest.TestCase):
    def test_replay(self):
        item = owner("A", 1)
        peer = Peer(
            "A", item["run"], lambda nonce: json.dumps({**item, "nonce": nonce})
        )
        self.assertEqual(peer.read("/site")["body"], "a-static")
        peer.exchange = lambda _: json.dumps({**item, "nonce": "stale"})
        with self.assertRaises(ValueError):
            peer.read("/catalog")

    def test_replacement(self):
        item = owner("A", 1)
        peer = Peer(
            "A", item["run"], lambda nonce: json.dumps({**item, "nonce": nonce})
        )
        peer.read("/health")
        old = deepcopy(item)
        for key in (
            "engine",
            "boot",
            "instance",
            "generation",
            "binding",
            "body",
            "revision",
            "run",
            "node",
        ):
            with self.subTest(key=key), self.assertRaises(ValueError):
                item = {**old, key: "b" * len(old[key])}
                peer.read("/health")
        item = owner("A", 2)
        peer.read("/health")
        item = old
        with self.assertRaises(ValueError):
            peer.read("/site")

    def test_complete_trace(self):
        result = audit(*fixture())
        self.assertEqual(sum(result["served"].values()), 90)

    def test_reject_incomplete_or_inconsistent_evidence(self):
        for mutate in (
            lambda a, r, e, b: r.pop(10),
            lambda a, r, e, b: e.pop(),
            lambda a, r, e, b: b["A"].update(instance=a["A"]["instance"]),
            lambda a, r, e, b: r[30].update(code=503),
            lambda a, r, e, b: r[20]["data"].update(instance="wrong"),
            lambda a, r, e, b: r[22].update(eligible={}),
            lambda a, r, e, b: r[12].update(start=14),
            lambda a, r, e, b: r[86].update(served={}),
            lambda a, r, e, b: r[8]["data"].update(body="wrong"),
            lambda a, r, e, b: b["B"].update(engine="changed"),
            lambda a, r, e, b: e[2].update(at=19),
        ):
            data = fixture()
            mutate(*data)
            with self.assertRaises(ValueError):
                audit(*data)
