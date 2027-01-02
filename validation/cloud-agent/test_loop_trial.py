"""Host-independent checks. No device, mount or root access required."""

import stat
from types import SimpleNamespace
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import loop_trial as trial


class LoopGuard(unittest.TestCase):
    def test_missing_bind(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(ValueError, "missing mount"):
                trial.verify_mount(Path(directory), "no-device")

    def test_backing(self):
        path = Path("unused")
        info = SimpleNamespace(st_uid=0, st_gid=0, st_mode=stat.S_IFREG | 0o600,
                               st_dev=1, st_nlink=1, st_ino=17, st_size=4096, st_blocks=8)
        with patch.object(Path, "lstat", return_value=info):
            self.assertEqual(trial.check_file(path, 1, 4096), 17)
            for field, value, message in (
                ("st_uid", 1000, "owner or mode"),
                ("st_gid", 1000, "owner or mode"),
                ("st_mode", stat.S_IFLNK | 0o600, "owner or mode"),
                ("st_mode", stat.S_IFREG | 0o644, "owner or mode"),
                ("st_dev", 2, "identity"),
                ("st_nlink", 2, "identity"),
                ("st_size", 8192, "allocation"),
                ("st_blocks", 7, "allocation"),
            ):
                with self.subTest(field=field), patch.object(info, field, value):
                    with self.assertRaisesRegex(ValueError, message):
                        trial.check_file(path, 1, 4096)

    def test_multiple_loops(self):
        with patch.object(trial, "output", return_value="/dev/loop1: x\n/dev/loop2: y"):
            self.assertFalse(trial.associated("/dev/loop1"))


if __name__ == "__main__":
    unittest.main()
