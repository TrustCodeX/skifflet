"""Offline negative tests for the cross-boot checks and export boundary."""
import io
import json
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch

import audit
from test_analysis import example


def series():
    for row in example():
        n = row["density"]
        active = int(row["phase"] != "clean")
        docker = active if row["engine"] == "docker" else 0
        row.update(runtime_count=docker, runtime_pss_kib=docker * 100,
                   shim_count=docker * n, shim_pss_kib=docker * n * 100,
                   engine_cgroup_kib=active * 50, workload_cgroup_kib=n * 10)
        yield row


class AuditTests(unittest.TestCase):
    def test_marker_pairs(self):
        first = "s5 ready 00000000000000000018"
        second = "s5 check 00000000000000000018"
        audit.journal("unrelated\n" + second + "\n" + first, 1)
        for bad in (first, first + "\n" + first, first + "\n" + second + "\n" + second,
                    "s5 ready 18", first + "\n" + second[:-1] + "9"):
            with self.subTest(data=bad), self.assertRaises(ValueError):
                audit.journal(bad, 1)

    def test_engine_inventory_and_charges(self):
        rows = list(series())
        for row in rows:
            audit.assert_profile(row)
        for index, field, value in [(0, "engine_cgroup_kib", 1), (1, "runtime_count", 1),
                                    (3, "workload_cgroup_kib", 0), (6, "runtime_count", 0),
                                    (9, "shim_count", 99), (2, "recovery_us", 0)]:
            with self.subTest(field=field), self.assertRaises(ValueError):
                audit.assert_profile(dict(rows[index], **{field: value}))

    def test_reused_boot(self):
        with patch.object(audit, "read_guest", return_value=("same", [], [], "vCPUs 1")):
            with self.assertRaisesRegex(ValueError, "repeated boot"):
                audit.audit(None, "", 2)

    def test_mixed_cpu_profiles(self):
        inputs = [("first", [], [], "vCPUs 1"), ("other", [], [], "vCPUs 2")]
        with patch.object(audit, "read_guest", side_effect=inputs):
            with self.assertRaisesRegex(ValueError, "mixed CPU"):
                audit.audit(None, "", 2)

    def test_dirty_reference_archive(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.gz"
            with tarfile.open(path, "w:gz") as out:
                out.addfile(tarfile.TarInfo("s5/controller.db"), io.BytesIO())
            with self.assertRaisesRegex(ValueError, "unexpected Skifflet"):
                audit.audit_archive(path, "boot", 0)

    def test_full_series_required_before_export(self):
        rows = list(series())
        overhead = [{"observer_cpu_us": 1}] * len(rows)
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / "safe"
            with self.assertRaises(ValueError):
                audit.export(rows[:-1], overhead[:-1], out)
            with self.assertRaises(ValueError):
                audit.export([dict(rows[0], boot="private"), *rows[1:]], overhead, out)
            self.assertFalse(out.exists())
            audit.export(rows, overhead, out)
            self.assertEqual(len((out / "observer.csv").read_text().splitlines()), 51)
            self.assertEqual([json.loads(s) for s in (out / "series.jsonl").read_text().splitlines()], rows)
            with self.assertRaises(FileExistsError):
                audit.export(rows, overhead, out)
