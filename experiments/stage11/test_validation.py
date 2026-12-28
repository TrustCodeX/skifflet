"""Offline controls. All identities and responses in this file are synthetic."""

import unittest

from audit import compare, observe, scan_nonces
from fixture import CALLERS, HOSTS, PORT, PROVIDERS, SCHEMA, SCOPE
from forecast import forecast


def peer(h, status):
    return {"host": h, "instance": h, "status": status}


def snapshot(mode="direct", generation=1):
    reports = []
    evidence = []
    for h, address in HOSTS.items():
        svc, op = (
            ("payments", "charge") if h in PROVIDERS else ("checkout", "place_order")
        )
        instance = "new" if generation == 2 and h == "C" else h
        frame = {
            "scope": SCOPE,
            "schema": SCHEMA,
            "kind": "snapshot",
            "coverage": "complete",
            "host": h,
            "generation": generation,
            "sequence": 1,
            "observed_ns": 1,
            "instance": instance,
            "invocation": "run-" + instance,
            "service": svc,
            "workload": svc + "-" + h,
            "revision": "v1",
            "interface": op,
            "ready": True,
            "source": "fixture",
            "liveness": "live",
            "drain": "accepting",
            "address": address,
            "port": PORT,
            "binding": instance + "-tls",
            "network": "internal",
            "protocol": "tls-json",
        }
        reports.append({"principal": h, "frame": frame, "received": generation * 100})
    if mode != "inventory":
        for h in CALLERS:
            c = peer("C", "denied" if h == "D" else "charged")
            if h == "A" and mode == "gateway":
                c = {**peer("B", "charged"), "upstream": c}
            for target, response in (("B", peer("B", "charged")), ("C", c)):
                stale = mode == "stale" and (h, target) == ("E", "C")
                evidence.append(
                    {
                        "at": 81 if stale else 101,
                        "result": {**peer(h, "checked"), "paths": {target: response}},
                    }
                )
    return {
        "mode": mode,
        "reports": reports,
        "evidence": evidence,
        "now": generation * 100 + 1,
    }


class Validation(unittest.TestCase):
    def test_ttl_and_policy(self):
        answers = forecast(snapshot("stale"))
        self.assertEqual(
            [answers[h]["impact"] for h in CALLERS],
            ["reduced redundancy", "blocked", "unknown"],
        )
        self.assertEqual(forecast(snapshot())["E"]["after"]["state"], "available")

    def test_gateway_requires_upstream_proof(self):
        sample = snapshot("gateway")
        self.assertEqual(forecast(sample)["A"]["impact"], "blocked")
        sample["evidence"][1]["result"]["paths"]["C"]["upstream"]["instance"] = "other"
        with self.assertRaisesRegex(ValueError, "binding"):
            forecast(sample)

    def test_replacement_discards_old_success_and_denial(self):
        new = snapshot("inventory", 2)
        previous = snapshot()
        # Keep the original calls fresh so only the binding can invalidate them.
        for item in new["reports"]:
            item["received"] = 102
        new["now"] = 103
        answers = forecast(previous, new)
        for h in CALLERS:
            self.assertEqual(answers[h]["impact"], "unknown")

    def test_publisher_scope(self):
        sample = snapshot()
        sample["reports"][1]["frame"]["scope"] = ["other", "lab", "stage11"]
        with self.assertRaises(PermissionError):
            forecast(sample)

    def test_identity_spoof(self):
        sample = snapshot()
        sample["reports"][2]["principal"] = "B"
        with self.assertRaises(ValueError):
            forecast(sample)

    def test_mismatch_even_when_order_succeeds(self):
        answer = forecast(snapshot())["A"]["before"]
        with self.assertRaisesRegex(ValueError, "candidate mismatch"):
            compare(answer, "B")

    def test_replayed_request(self):
        reply = {**peer("B", "charged"), "nonce": "0" * 24}
        with self.assertRaisesRegex(ValueError, "duplicate"):
            scan_nonces([reply, reply], set())

    def test_restored_relay_cannot_skip_c(self):
        order = {
            **peer("A", "checked"),
            "paths": {
                "B": peer("B", "charged"),
                "C": {**peer("B", "charged"), "upstream": peer("B", "charged")},
            },
            "placed": True,
        }
        with self.assertRaisesRegex(ValueError, "identity"):
            observe(order, {h: h for h in HOSTS}, "A", True, False)
