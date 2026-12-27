"""Local tests. No VM outside this subprocess tree is signalled."""
from pathlib import Path
import os
import shutil
import signal
import subprocess
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parent / "target"
CLI = ROOT / "skifflet-mac"


def vm_processes():
    output = subprocess.check_output(["ps", "-axo", "pid=,comm="], text=True)
    return {line.split()[0] for line in output.splitlines()
            if line.endswith("/com.apple.Virtualization.VirtualMachine")}


def run(*args):
    return subprocess.run(args, capture_output=True, text=True, timeout=90)


class SessionTests(unittest.TestCase):
    def test_self_check(self):
        self.assertEqual(run(CLI, "self-test").returncode, 0)
        self.assertEqual(run(CLI, "doctor").returncode, 0)
        self.assertNotEqual(run(CLI, "smoke", "unreviewed").returncode, 0)

    def test_modified_images(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            host = Path(tmp) / CLI.name
            shutil.copy2(CLI, host)
            kernel = host.parent / "Image"
            kernel.write_bytes(b"invalid")
            rejected = run(host, "smoke")
            self.assertNotEqual(rejected.returncode, 0)
            self.assertIn("digest mismatch for Image", rejected.stderr)
            kernel.unlink()
            os.link(ROOT / "Image", kernel)
            (host.parent / "guest.cpio.gz").write_bytes(b"invalid")
            rejected = run(host, "smoke")
            self.assertNotEqual(rejected.returncode, 0)
            self.assertIn("digest mismatch for guest.cpio.gz", rejected.stderr)

    def wait_for_shutdown(self, pids):
        deadline = time.monotonic() + 5
        while pids & vm_processes() and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertFalse(pids & vm_processes(), "extra VM process still present")

    def test_interrupt(self):
        original = vm_processes()
        with subprocess.Popen([CLI, "smoke"], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              text=True) as task:
            deadline = time.monotonic() + 5
            while not (new := vm_processes() - original):
                if task.poll() is not None or time.monotonic() >= deadline:
                    task.terminate()
                    self.fail("did not see a VM process")
                time.sleep(0.02)
            time.sleep(0.25)
            task.send_signal(signal.SIGINT)
            stdout, stderr = task.communicate(timeout=10)
            self.assertNotEqual(task.returncode, 0)
            self.assertIn("interrupted", stderr)
            self.assertNotIn("PASS", stdout)
        self.wait_for_shutdown(new)

    def test_repeated_boot(self):
        original = vm_processes()
        for trial in range(5):
            with self.subTest(trial=trial):
                finished = run(CLI, "smoke")
                self.assertEqual(finished.returncode, 0, finished.stderr)
                self.assertEqual(finished.stdout.count("PASS  "), 5)
                self.assertNotIn("SKIFFLET/", finished.stdout)
                self.wait_for_shutdown(vm_processes() - original)


if __name__ == "__main__":
    unittest.main()
