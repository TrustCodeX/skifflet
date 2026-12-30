"""Synthetic controls. No guest, sockets, credentials or daemon required."""

import copy
import hashlib
import struct
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import compare
import run


def synthetic():
    def model(site):
        return {
            "networks": {"back": {"internal": True}},
            "secrets": {"pw": {"file": "/run/example"}},
            "services": {
                "api": {
                    "cpus": "1",
                    "mem_limit": "96m",
                    "environment": {"SITE_NAME": site},
                    "secrets": ["pw"],
                }
            },
        }

    def read(hit, site="updated", amount=100):
        return {"value": amount, "site": site, "hit": hit}

    def sample(op, containers, instances, reads):
        return {
            "op": op,
            "bindings": ["127.0.0.1:18080"],
            "container": containers,
            "instance": instances,
            "db_denied": True,
            "connect_errno": 101,
            "invoices": reads,
            "controls": {
                "api": [65532, 1, 100663296, 64],
                "edge": [65528, 1, 100663296, 64],
                "db": [70, 1, 268435456, 64],
                "cache": [65528, 1, 100663296, 64],
            },
        }

    names = ["api", "cache", "db", "edge"]
    return {
        "engine": "skifflet",
        "held": True,
        "sha256": compare.HASHES.copy(),
        "config": {"shop.yaml": model("original"), "next.yaml": model("updated")},
        "events": [
            sample(
                "up",
                names,
                names,
                [
                    read(False, "original", 1),
                    read(False, "original"),
                    read(True, "original"),
                ],
            ),
            sample("repeat", [], [], [read(True, "original")]),
            sample("update", ["api"], ["api"], [read(True)]),
            sample("restart", [], ["cache"], [read(False), read(True)]),
            {"op": "down", "idle": True, "volumes": 1},
            sample("fresh", names, names, [read(False)]),
            {"op": "down", "idle": True, "volumes": 1},
        ],
    }


class Controls(unittest.TestCase):
    def setUp(self):
        self.report = synthetic()
        self.events = self.report["events"]
        compare.check(self.report)

    def test_inputs(self):
        original = (HERE / "shop.yaml").read_bytes()
        for name, data in [
            ("shop.yaml", original),
            ("next.yaml", original.replace(b"original", b"updated")),
        ]:
            self.assertEqual(hashlib.sha256(data).hexdigest(), compare.HASHES[name])

    def test_normalization_preserves_target(self):
        a = self.report["config"]["shop.yaml"]
        b = copy.deepcopy(a)
        service = b["services"]["api"]
        service.update(
            cpus=1,
            mem_limit="100663296",
            secrets=[{"source": "pw", "target": "/run/secrets/pw"}],
        )
        self.assertEqual(compare.normalize(a), compare.normalize(b))
        service["secrets"][0]["target"] = "/other"
        self.assertNotEqual(compare.normalize(a), compare.normalize(b))

    def test_lost_write(self):
        self.events[-2]["invoices"][0]["value"] = 0
        with self.assertRaisesRegex(ValueError, "fresh invoice"):
            compare.check(self.report)

    def test_undeclared_publication(self):
        self.events[2]["bindings"].append("0.0.0.0:5432")
        with self.assertRaisesRegex(ValueError, "binding drift"):
            compare.check(self.report)

    def test_missing_restart(self):
        del self.events[3]
        with self.assertRaisesRegex(ValueError, "event order"):
            compare.check(self.report)

    def test_spurious_recreation(self):
        self.events[1]["container"] = ["db"]
        with self.assertRaisesRegex(ValueError, "repeat identity"):
            compare.check(self.report)

    def test_dependency(self):
        self.report["held"] = False
        with self.assertRaisesRegex(ValueError, "dependency"):
            compare.check(self.report)

    def test_refuse_dynamic_init(self):
        with tempfile.TemporaryDirectory() as directory:
            f = Path(directory) / "init"
            elf = bytearray(120)
            elf[:6] = b"\x7fELF\x02\x01"
            elf[18:20] = b">\0"
            struct.pack_into("<Q", elf, 32, 64)
            struct.pack_into("<HH", elf, 54, 56, 1)
            struct.pack_into("<I", elf, 64, 3)
            f.write_bytes(elf)
            with self.assertRaisesRegex(ValueError, "musl"):
                run.check_helper(f)


if __name__ == "__main__":
    unittest.main()
