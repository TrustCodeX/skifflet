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
        (self.path / "runtime").mkdir()
        self.bundle = self.path / "bundle"
        (self.bundle / "rootfs").mkdir(parents=True)
        self.payload = self.bundle / "rootfs/fixture"
        self.payload.write_bytes(b"synthetic")
        self.template = Path(__file__).with_name("config.template.json")
        self.config = self.bundle / "config.json"
        self.config.write_text(self.template.read_text().replace("@ID@", self.token).replace("@MODE@", "exit42"))
        self.oci = self.path / "oci"
        self.oci.write_text(json.dumps(dict(id=self.token, status="created", pid=200,
                                            useSystemd=False, bundle=str(self.bundle))))
        self.unit = f"skifflet-{self.token}.service"
        self.base.joinpath(self.series + ".json").write_text(
            json.dumps(dict(mode="series", binary="hash", boot="boot", fixture=audit.sha(self.payload),
                            template=audit.sha(self.template))))
        intent = dict(invocation=self.token, unit=self.unit, boot="boot", run=self.series,
                      case="exit42", binary="hash", reserved_instance="instance", fixture=audit.sha(self.payload),
                      config=audit.sha(self.config))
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
        row = dict(case="exit42", result=["exit-code", "exited", "42"], streams=2, collected=True, cleaned=True)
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
        with self.assertRaisesRegex(ValueError, "unexpected exit"):
            self.read()


    def test_foreign_bundle(self):
        self.oci.write_text(self.oci.read_text().replace(str(self.bundle), "/other"))
        with self.assertRaisesRegex(ValueError, "OCI state"):
            self.read()

    def test_other_driver(self):
        self.oci.write_text(self.oci.read_text().replace("false", "true"))
        with self.assertRaisesRegex(ValueError, "OCI state"):
            self.read()

    def test_payload_drift(self):
        self.payload.write_bytes(b"other fixture")
        with self.assertRaisesRegex(ValueError, "payload changed"):
            self.read()

    def test_config_drift(self):
        self.config.write_text("{}")
        with self.assertRaisesRegex(ValueError, "config changed"):
            self.read()

    def test_incomplete_deletion(self):
        (self.path / "runtime/state.json").write_text("{}")
        with self.assertRaisesRegex(ValueError, "runtime state"):
            self.read()

    def test_overlap_requires_a_real_wait(self):
        # A successful stop without a positive wait count cannot prove forced overlap.
        path = self.path / "intent"
        intent = json.loads(path.read_text())
        self.config.write_text(self.config.read_text().replace('"exit42"', '"term"'))
        intent.update(case="stop", config=audit.sha(self.config))
        (self.path / "result").write_text(self.result.replace("exit-code", "success").replace("status=42", "status=0"))
        (self.path / "verified").write_text(json.dumps(dict(
            case="stop", result=audit.OK, streams=2, collected=True, cleaned=True)))
        profile = json.loads((self.base / (self.series + ".json")).read_text())
        profile["mode"] = "overlap"
        stop = self.path / "stop"
        prefix = (self.path / "handoff").read_text() + "disposition=caught\nwait_samples="
        stop.write_text(prefix + "0\n")
        with self.assertRaisesRegex(ValueError, "stop target"):
            audit.inspect_trial(self.path, intent, profile)
        stop.write_text(prefix + "1\n")
        manager, entry = audit.inspect_trial(self.path, intent, profile)
        self.assertEqual((manager, entry["result"]), ("one", audit.OK))
