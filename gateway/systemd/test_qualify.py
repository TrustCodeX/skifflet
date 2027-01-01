"""Exercise handoff acceptance without a service manager or host privileges."""
import copy
import unittest
from unittest.mock import patch

import qualify


class Acceptance(unittest.TestCase):
    def setUp(self):
        self.view = dict(service="pulse", interface="http", eligible=["A", "B"], sources={
            host: dict(eligible=True, membership="ready", instance=host, revision="r")
            for host in ("A", "B")
        })
        self.expected = qualify.identities(self.view)
        self.nodes = {host: dict(eligible=True, streak=2) for host in ("A", "B")}
        self.metrics = [f'pulse_ha_healthy{{node="{host}"}} 1' for host in ("A", "B")]
        self.replies = iter("BABABA")

    def read(self, path):
        if path == "/pulse":
            return {"node": next(self.replies)}
        return {"/catalog": self.view, "/status": {"nodes": self.nodes},
                "/metrics": self.metrics}[path]

    def check(self):
        with patch.object(qualify, "get", self.read):
            return qualify.qualify(self.expected)

    def test_unchanged_and_alternating(self):
        self.assertEqual(self.check(), self.expected)

    def test_changed_revision_or_instance(self):
        for field in ("revision", "instance"):
            snapshot = copy.deepcopy(self.view)
            self.view["sources"]["B"][field] = "other"
            with self.assertRaises(ValueError):
                self.check()
            self.view = snapshot

    def test_incomplete_probes(self):
        self.nodes["A"]["streak"] = 1
        with self.assertRaises(ValueError):
            self.check()

    def test_metric_disagreement(self):
        self.metrics.pop()
        with self.assertRaises(ValueError):
            self.check()

    def test_unbalanced(self):
        self.replies = iter("AAAAAA")
        with self.assertRaises(ValueError):
            self.check()
