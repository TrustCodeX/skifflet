"""Unprivileged tests. No manager, OCI runtime, Linux guest or root access."""

import csv
import json
from pathlib import Path
import tempfile
import unittest

from audit import CASES, verify
from review import unique

TOKEN = "a" * 32
MANAGER = "b" * 32
IDENTITY = f"invocation={TOKEN}\nmanager={MANAGER}\nboot=test\npid=42\nstart=15\n"
UNIT = f"skifflet-{TOKEN}.service"


class Evidence(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / TOKEN
        (self.path / "runtime").mkdir(parents=True)
        self.active = dict(InvocationID=MANAGER, MainPID="42")
        self.save("intent", case="claimed", invocation=TOKEN, boot="test", begin=1)
        self.save("checked", at=2)
        self.save("observed", at=3, manager=self.active)
        self.save("offline", at=5, pid=42)
        self.save("oci", pid=42, status="created")
        self.save("collected", at=30)
        self.save("final", empty=True, end=40, markers=[], gate=[2, 0, 0])
        for item in ("launcher", "created", "handoff"):
            self.record(item)
        self.record("decision", "winner=release\nat=4")
        self.record("armed", f"timer=s8d{TOKEN}.timer\ndeadline=10")
        self.record("timeout", "helper=test-helper\ncheck=11\nend=14\naction=stop")
        self.result("timeout", "killed", "KILL")

    def save(self, name, **values):
        target = self.path / name
        current = json.loads(target.read_text()) if target.exists() else {}
        target.write_text(json.dumps(current | values))

    def record(self, name, extra=""):
        (self.path / name).write_text(IDENTITY + extra)

    def result(self, result, kind, status):
        self.record(
            "result",
            f"writer=0::/skifflet.slice/{UNIT}/.control\nresult={result}\nkind={kind}\nstatus={status}",
        )

    def reject(self, reason):
        with self.assertRaisesRegex(ValueError, reason):
            verify(self.path)

    def test_claim_does_not_prove_execution(self):
        row = verify(self.path)
        self.assertEqual((row["entered"], row["winner"], row["action"]), (0, "release", "stop"))
        self.save("final", markers=["stage1 out 1"])
        self.reject("streams")

    def test_cancellation_prevents_late_release(self):
        self.save("intent", case="cancel")
        self.record("decision", "winner=cancel\nat=3")
        self.record("timeout", "helper=checker\ncheck=11\nend=13\naction=stopping")
        self.record("cancelled")
        self.record("refused")
        self.assertEqual(verify(self.path)["winner"], "cancel")
        self.record("start")
        self.reject("start intent")

    def test_conflicting_decisions(self):
        self.record("decision", "winner=release\nwinner=cancel")
        self.reject("duplicate evidence")

    def test_early_checker(self):
        self.record("timeout", "helper=checker\ncheck=9\naction=stop")
        self.reject("deadline")

    def test_late_cleanup(self):
        self.save("collected", at=5_000_000)
        self.save("final", end=6_000_000)
        self.reject("late teardown")

    def test_replayed_checker_id(self):
        self.save("intent", case="retry")
        self.record("failed-check", "helper=test-helper\ncheck=10")
        self.reject("manager retry")

    def test_wrong_unit_identity(self):
        self.save("observed", manager=self.active | dict(MainPID="43"))
        self.reject("manager")

    def test_lost_reply_preserves_process(self):
        self.save("intent", case="lost")
        self.record("start")
        self.record("timeout", "helper=checker\ncheck=11\nend=14\naction=passed")
        self.result("success", "exited", "0")
        self.save("final", markers=["stage1 err 1", "stage1 out 1"], gate=[1, 1, 0])
        self.save("requested", at=19)
        for name, at in (("executing", 6), ("survived", 16)):
            self.save(name, at=at, manager=self.active, start="15", handler=True)
        self.assertEqual(verify(self.path)["action"], "passed")
        self.save("survived", start="16")
        self.reject("handler")

    def test_expiry_and_pass_cannot_both_win(self):
        self.save("intent", case="race")
        self.record("start")
        self.record("timeout", "helper=checker\ncheck=11\nend=14\naction=refused")
        self.result("exit-code", "exited", "125")
        self.save("final", gate=[2, 1, 1])
        self.assertEqual(verify(self.path)["status"], "125")
        self.save("final", gate=[1, 1, 1])
        self.reject("gate")

    def test_exit_failure_after_gate(self):
        self.save("intent", case="badexec")
        self.record("start")
        self.record("timeout", "helper=checker\ncheck=11\nend=14\naction=completed")
        self.save("final", gate=[1, 1, 0])
        self.result("exit-code", "exited", "126")
        self.assertEqual(verify(self.path)["status"], "126")
        self.result("success", "exited", "0")
        self.reject("badexec")

    def test_external_watchdog_disqualifies_run(self):
        self.save("emergency", at=29)
        self.reject("safety stop")

    def test_unowned_runtime(self):
        (self.path / "runtime" / "leftover").touch()
        self.reject("cleanup")

    def test_reused_id(self):
        with self.assertRaisesRegex(ValueError, "reused"):
            unique({TOKEN}, TOKEN)


class Published(unittest.TestCase):
    def test_complete_ordered_rounds(self):
        report = Path(__file__).parent / "results" / "series.csv"
        with report.open() as f:
            rows = list(csv.DictReader(f))
        names = ["exit0", "replacement", *CASES[1:]]
        self.assertEqual([r["case"] for r in rows], names * 100)
        self.assertEqual(sum(r["action"] == "stop" for r in rows), 300)
        self.assertEqual(sum(r["case"] == "cancel" and r["entered"] == "0" for r in rows), 100)
        self.assertTrue(all(int(row["elapsed_us"]) <= 18_000_000 for row in rows))
        self.assertTrue(
            all(
                row["result"] == "success"
                for row in rows
                if row["case"]
                in ("slow-observed", "fast-observed", "fast-direct", "replacement", "lost")
            )
        )
        self.assertTrue(all(row["result"] == "timeout" for row in rows if row["case"] == "slow-direct"))
        self.assertEqual(
            list(rows[0]),
            [
                "case",
                "winner",
                "entered",
                "gate",
                "action",
                "result",
                "kind",
                "status",
                "streams",
                "late_us",
                "elapsed_us",
            ],
        )
