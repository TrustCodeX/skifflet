"""Synthetic controls for the auditor. These do not qualify a real boot."""

import tempfile
import unittest
from pathlib import Path

from audit import handoff, monitor
from roll import PLAN, TOTAL, digest, receipt, validate

RUN = "ab" * 16


def order(i):
    return [i, RUN, digest(["order", i])[:32], digest(i), digest(["event", i])[:32]]


def sample(i, prior):
    guest, version, binary = PLAN[i]
    rows = [order(n) for n in range(TOTAL + i)]
    acks = list(map(receipt, rows))
    info = {
        "step": i,
        "run": RUN,
        "prior": digest(acks),
        "os": version,
        "binary": binary,
        "kernel": "6.12.117+deb13-amd64",
        "recover": version == 15,
        "vm": digest(guest),
        "disk": digest(["disk", guest]),
        "revision": digest("v1"),
        "image": digest("site"),
    }
    for key in ("generation", "boot", "instance", "engine"):
        info[key] = digest([key, i])
    result = rows + [order(len(rows))]
    events = [
        ("ready", info),
        ("ack", receipt(result[-1])),
        *(("row", r) for r in result),
        (
            "stable",
            {
                "count": len(result),
                "probes": 21,
                "receipts": digest(list(map(receipt, result))),
            },
        ),
    ]
    return rows, acks, RUN, events, prior


class Reject(unittest.TestCase):
    def setUp(self):
        self.history = []
        for i in range(5):
            result, acks, info = handoff(*sample(i, self.history))
            self.history.append(info)
        self.assertEqual((len(result), len(acks)), (45, 45))

    def test_stale_rollback(self):
        rows, acks, run, events, prior = sample(4, self.history[:4])
        with self.assertRaises(ValueError):
            handoff(rows[:-1], acks[:-1], run, events, prior)

    def test_replacement_cannot_reuse_owner(self):
        for key in ("boot", "generation", "engine", "instance"):
            data = sample(4, self.history[:4])
            data[3][0][1][key] = self.history[0][key]
            with self.assertRaises(ValueError):
                handoff(*data)

    def test_rollback_components_and_placement(self):
        for key in (
            "disk",
            "vm",
            "os",
            "binary",
            "recover",
            "revision",
            "image",
            "prior",
            "kernel",
            "step",
        ):
            data = sample(4, self.history[:4])
            data[3][0][1][key] = (
                self.history[2][key]
                if key not in ("revision", "image", "kernel")
                else digest("changed")
            )
            with self.assertRaises(ValueError):
                handoff(*data)

    def test_stale_or_foreign_ack(self):
        for index in (0, 39, 42):
            rows, acks, run, _, _ = sample(4, self.history[:4])
            acks[index][-1] = digest("unrelated")[:32]
            with self.assertRaises(ValueError):
                validate(run, rows, acks, 44)

    def test_incomplete_or_changed_output(self):
        for index in (0, 1, 2, -2, -1):
            data = sample(2, self.history[:2])
            del data[3][index]
            with self.assertRaises(ValueError):
                handoff(*data)
        data = sample(2, self.history[:2])
        data[3][-2][1][-1] = digest("changed")[:32]
        with self.assertRaises(ValueError):
            handoff(*data)

    def test_monitor(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "guard"
            lines = []
            for i in range(35):
                step = {1: "start", 8: "ready", 28: "stable", 32: "off"}.get(
                    i, "free 5500"
                )
                lines.append(f"S88H 2027-01-01T00:00:{i:02d}Z {step}")
            path.write_text("\n".join(lines))
            self.assertEqual(monitor(path)[1], 5500)
            for bad in (
                lines[:10] + lines[23:],
                lines[1:],
                lines[:-3],
                lines[::-1],
                [line.replace("5500", "3050") for line in lines],
            ):
                path.write_text("\n".join(bad))
                with self.assertRaises(ValueError):
                    monitor(path)
