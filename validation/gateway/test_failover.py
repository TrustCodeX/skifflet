import copy
import unittest

from failover import audit


class Failover(unittest.TestCase):
    def setUp(self):
        self.start = {"nodes": {
            h: dict(eligible=True, streak=2, instance=h, revision="r", down_events=0)
            for h in ("A", "B")
        }, "retries": 0, "unavailable": 0}
        self.end = copy.deepcopy(self.start)
        self.end["nodes"]["B"]["down_events"] += 1
        self.end["retries"] = 1
        self.rows = [
            dict(code=200, served="A", before="A", after="A",
                 membership="unavailable" if i < 9 else "ready")
            for i in range(10)
        ]
        self.rows.extend(dict(code=200, served=h, before="AB", after="AB",
                              membership="ready") for h in "BABABABA")

    def test_one_retry_is_safe(self):
        result = audit("B", self.start, self.rows, self.end)
        self.assertEqual(result["peer_only"], 10)
        self.assertEqual(result["successful"], 18)

    def test_reject_ambiguous_evidence(self):
        for i, bad in ((0, {"served": "B"}), (9, {"membership": "unavailable"}),
                       (1, {"code": 0}), (0, {"before": ""}), (-1, {"served": "B"})):
            rows = copy.deepcopy(self.rows)
            rows[i].update(bad)
            with self.subTest(index=i, bad=bad), self.assertRaises(ValueError):
                audit("B", self.start, rows, self.end)

    def test_reject_hidden_replacement_and_multiple_losses(self):
        for key, value in (("down_events", 2), ("instance", "other"), ("revision", "new")):
            end = copy.deepcopy(self.end)
            end["nodes"]["B"][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                audit("B", self.start, self.rows, end)
