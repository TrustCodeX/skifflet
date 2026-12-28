"""Independent assertions for ADR 0008 and ADR 0009."""
import copy
from dataclasses import replace
import json
import unittest

from impact import assess, count, path, review_candidates
from scenarios import SCOPE, scenario


def source(view, host):
    return next(p for _, h in view.inventory.hosts for p in h.placements if p.row.key.host == host)


def answer(view, host="A", drain=("B",)):
    return assess(view, source(view, host), "buy" if host == "S" else "place_order", drain)


def primary(view, host="A"):
    return answer(view, host)["after"]["dependencies"][0]


class Impact(unittest.TestCase):
    def test_worked_example(self):
        view = scenario()
        expected = {"A": ("reduced redundancy", 2, 1, "confirmed path"),
                    "D": ("blocked", 1, 0, "authorization denied"),
                    "E": ("unknown", 1, 0, "evidence expired (age 30s)")}
        for host, (impact, before, after, reason) in expected.items():
            with self.subTest(host=host):
                result = answer(view, host)
                self.assertEqual(result["impact"], impact)
                self.assertEqual(count(result["before"]["dependencies"][0]), before)
                self.assertEqual(count(primary(view, host)), after)
                self.assertEqual(primary(view, host)["candidates"][1]["reason"], reason)

    def test_preexisting_failure(self):
        view = scenario("second-drain")
        self.assertEqual(answer(view, "A", ("C",))["impact"], "blocked")
        self.assertEqual(answer(view, "D", ("C",))["impact"], "already blocked")
        self.assertEqual(answer(scenario(), "A", ("B", "C"))["impact"], "blocked")

    def test_independent_expiration(self):
        host = primary(scenario("expired-host"))["candidates"][1]
        route = primary(scenario("expired-path"))["candidates"][1]
        self.assertEqual((host["state"], route["state"]), ("unknown", "unknown"))
        self.assertEqual(host["reason"], "lease expired")
        self.assertEqual(host["paths"][0]["state"], "reachable")
        self.assertEqual(route["expires"], 120)
        self.assertEqual(route["paths"][0]["evidence"][0]["age"], 30)

    def test_loss_does_not_imply_failure(self):
        self.assertEqual(primary(scenario("lost-b"))["candidates"][1]["state"], "eligible")
        self.assertEqual(answer(scenario("lost-both"))["before"]["state"], "unknown")
        for case in ("duplicate", "gap", "disconnected"):
            self.assertEqual(answer(scenario(case))["impact"], "unknown")
        for case in ("resync", "reconnected"):
            current = scenario(case)
            self.assertEqual([answer(current, h)["impact"] for h in "ADES"],
                             ["reduced redundancy", "blocked", "unknown", "reduced redundancy"])
            self.assertEqual(len(current.inventory.rows("payments")), 2)
            self.assertEqual(source(current, "C").expires, 129)
            self.assertEqual(source(current, "C").row, source(scenario(), "C").row)

    def test_address_reuse_and_two_addresses(self):
        dep = primary(scenario())
        self.assertEqual(count(dep), 1)
        self.assertEqual(len(dep["candidates"][1]["paths"]), 2)
        replacement = primary(scenario("replacement"))["candidates"][1]
        self.assertEqual(replacement["state"], "unknown")
        self.assertFalse(replacement["paths"][0]["evidence"])
        self.assertEqual(count(primary(scenario("reverified"))), 1)

    def test_readiness_and_optional_fallback(self):
        view = scenario("unready")
        self.assertIn("health", source(view, "C").row.ready)
        self.assertEqual(answer(view)["impact"], "already blocked")
        cache = answer(scenario())["after"]["dependencies"][1]
        self.assertEqual((cache["required"], cache["fallback"], cache["state"]),
                         (False, "bypass_cache", "blocked"))
        self.assertEqual(assess(view, source(view, "A"), "browse", {"B"})["after"]["state"], "available")

    def test_optional_cache_loss_keeps_payments_available(self):
        view = scenario("cache-drain")
        result = answer(view, "A", ("K",))
        self.assertEqual(result["impact"], "possible degradation")
        self.assertEqual(result["optional_losses"], ["cache.session"])
        self.assertEqual(result["after"]["state"], "available")
        self.assertEqual(count(result["after"]["dependencies"][0]), 2)
        self.assertEqual(answer(view, "D", ("B", "K"))["impact"], "blocked")

    def test_gateway_and_opaque_proxy(self):
        view = scenario("gateway")
        self.assertEqual(answer(view)["impact"], "blocked")
        self.assertEqual(primary(view)["candidates"][1]["reason"], "gateway drained on B")
        opaque = primary(scenario("opaque"), "D")
        self.assertEqual(opaque["state"], "unknown")
        self.assertEqual(count(opaque), 0)
        self.assertEqual(opaque["opaque"][0]["state"], "reachable")
        self.assertEqual(answer(scenario("incomplete"), "D")["impact"], "unknown")

    def test_upstream_alternatives_mapping_and_cycle(self):
        dep = primary(scenario(), "S")
        self.assertEqual([c["identity"]["host"] for c in dep["candidates"] if c["state"] == "eligible"], ["A"])
        self.assertEqual(dep["candidates"][1]["downstream"]["state"], "blocked")
        for case, marker in (("cycle", "cycle"), ("missing-map", "missing interface mapping")):
            result = answer(scenario(case), "S")
            self.assertIn(marker, json.dumps(result))
            self.assertEqual(result["after"]["state"], "unknown")

    def test_review_does_not_modify_the_contract(self):
        baseline, lost = scenario(), scenario("trace-loss")
        self.assertEqual(baseline.operations, lost.operations)
        self.assertEqual(answer(baseline), answer(lost))
        review, = review_candidates(lost, source(lost, "A"))
        self.assertEqual((review["provider"], review["coverage"], review["last_seen"]),
                         ("risk-api", "missing", 96))
        self.assertFalse(review_candidates(lost, source(lost, "D")))

    def test_path_evidence_requires_a_matching_context(self):
        view = scenario()
        sample = view.evidence[0]
        route = sample.route
        for change in (dict(network="other"), dict(resolver="old"), dict(authorization="other"),
                       dict(policy="updated"), dict(via=("other",)),
                       dict(caller=replace(route.caller, invocation="replacement")),
                       dict(endpoint=replace(route.endpoint, binding="reused"))):
            self.assertEqual(path(view, replace(route, **change), set())["state"], "unknown")

    def test_observation_strength_and_contradiction(self):
        view = scenario()
        obs = view.evidence[0]
        for stage, outcome, expected in [("tcp", "success", "unknown"), ("tls", "success", "unknown"),
                                          ("resolution", "success", "unknown"), ("tcp", "timeout", "unknown"),
                                          ("application", "card declined", "reachable")]:
            event = replace(obs, stage=stage, outcome=outcome)
            self.assertEqual(path(replace(view, evidence=(event,)), obs.route, ())["state"], expected)
        denial = replace(obs, stage="authorization", outcome="denied", source="policy")
        self.assertEqual(path(replace(view, evidence=(denial, obs)), obs.route, ())["state"], "unknown")

    def test_same_frozen_input(self):
        view = scenario()
        prior = copy.deepcopy(view)
        for drain in ("B", "C", "BC"):
            for host in "ADES":
                answer(view, host, drain)
        self.assertEqual(view, prior)
        self.assertEqual(answer(view), answer(prior))

    def test_cross_environment_and_future_observations(self):
        view = scenario()
        foreign = (SCOPE[0], "production", SCOPE[2])
        with self.assertRaises(PermissionError):
            replace(view, routes=(replace(view.routes[0], scope=foreign),))
        with self.assertRaises(PermissionError):
            assess(view, replace(source(view, "A"), scope=foreign), "place_order", {"B"})
        with self.assertRaises(ValueError):
            replace(view, evidence=(replace(view.evidence[0], at=101),))
