"""Negative controls for the evidence reader. No VM or root access required."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import audit


class EvidenceTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.series = "a" * 32
        self.token = "b" * 32
        self.path = self.base / self.token
        self.path.mkdir()
        (self.path / "root").mkdir()
        self.unit = f"skifflet-{self.token}.service"
        self.base.joinpath(self.series + ".json").write_text(
            json.dumps(dict(mode="series", binary="hash", boot="boot")))
        intent = dict(invocation=self.token, unit=self.unit, boot="boot", run=self.series,
                      case="exit42", binary="hash", reserved_instance="instance")
        (self.path / "intent").write_text(json.dumps(intent))
        self.header = f"invocation={self.token}\nmanager=one\nboot=boot\n"
        (self.path / "launcher").write_text(self.header + "pid=100\n")
        for key in ("created", "handoff", "start"):
            (self.path / key).write_text(self.header + "pid=200\nstart=300\n")
        checked = dict(manager=dict(InvocationID="one", MainPID="100"),
                       child=dict(ppid=1, start="300", pid=200))
        after = dict(InvocationID="one", MainPID="200", NotifyAccess="none")
        (self.path / "checked").write_text(json.dumps(checked))
        (self.path / "observed").write_text(json.dumps(after))
        self.result = self.header + f"writer=0::/skifflet.slice/{self.unit}/.control\n" \
            "result=exit-code\nkind=exited\nstatus=42\n"
        (self.path / "result").write_text(self.result)
        row = dict(case="exit42", result=["exit-code", "exited", "42"], streams=2, collected=True)
        (self.path / "verified").write_text(json.dumps(row))
        self.summary = self.base / (self.series + ".jsonl")
        self.summary.write_text(json.dumps(row) + "\n")

    def read(self):
        with patch.object(audit, "ORDER", ("exit42",)):
            return audit.inspect_series(self.base, self.series)

    def test_accept_joined_evidence(self):
        self.assertEqual(self.read()[0]["result"][-1], "42")

    def test_missing_result(self):
        (self.path / "result").unlink()
        with self.assertRaisesRegex(ValueError, "evidence set"):
            self.read()

    def test_cross_invocation_result(self):
        (self.path / "result").write_text(self.result.replace("manager=one", "manager=two"))
        with self.assertRaisesRegex(ValueError, "wrong result"):
            self.read()

    def test_launcher_instead_of_child(self):
        observed = self.path / "observed"
        observed.write_text(observed.read_text().replace("200", "100"))
        with self.assertRaisesRegex(ValueError, "handoff"):
            self.read()

    def test_repeated_summary(self):
        self.summary.write_text(self.summary.read_text() * 2)
        with self.assertRaisesRegex(ValueError, "out-of-order"):
            self.read()

    def test_changed_result(self):
        (self.path / "result").write_text(self.result.replace("status=42", "status=0"))
        with self.assertRaisesRegex(ValueError, "outcome"):
            self.read()
