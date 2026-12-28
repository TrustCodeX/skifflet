"""Interactive checks using a real controlling terminal on Apple silicon."""
import fcntl
import os
from pathlib import Path
import pty
import select
import signal
import struct
import subprocess
import sys
import termios
import time
import unittest

from commands import CommandImage
from shell import Console, INPUT_LIMIT
from test_session import ROOT, vm_processes

CLI = ROOT / "skifflet"
PROMPT = b"skifflet:/$ "
PACKAGE_PROMPT = b"skifflet[apk]:/# "


def owner(packages=False):
    # Keep the session leader alive until we can check the restored attributes.
    # macOS revokes the slave on session leader exit.
    os.setsid()
    fcntl.ioctl(0, termios.TIOCSCTTY, 0)
    before = termios.tcgetattr(0)
    options = ["--network=alpine"] if packages else []
    with subprocess.Popen([CLI, "run", *options, "-it", "alpine", "sh"]) as task:
        signal.signal(signal.SIGTERM, lambda *_: task.terminate())
        status = task.wait()
    if termios.tcgetattr(0) != before:
        return 236
    return status


def resize(fd, rows, cols):
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))


class Admission(unittest.TestCase):
    def console(self):
        reader, writer = os.pipe()
        self.addCleanup(os.close, reader)
        self.addCleanup(os.close, writer)
        relay = object.__new__(Console)
        relay.partial = bytearray()
        relay.pending = bytearray()
        relay.master = relay.size = None
        relay.port = reader
        relay.received = 0
        return relay, writer

    def test_split_frames(self):
        relay, writer = self.console()
        os.write(writer, b"S 28 11")
        relay.read_input()
        self.assertIsNone(relay.size)
        os.write(writer, b"0\nI Aw==\nI YWJj\n")
        relay.read_input()
        self.assertEqual(relay.size, (28, 110))
        self.assertEqual(relay.pending, b"\x03abc")

    def test_bad_input(self):
        for bad in [b"I YQ==\n", b"S 0 1\n", b"S 20 4097\n", b"S 30 80\nI !!\n",
                    b"SKIFFLET/1 CLEAN 1\n", b"x" * 1401]:
            relay, writer = self.console()
            os.write(writer, bad)
            with self.assertRaises(ValueError):
                relay.read_input()
        relay, writer = self.console()
        relay.received = INPUT_LIMIT
        os.write(writer, b"S 24 80\nI YQ==\n")
        with self.assertRaisesRegex(ValueError, "input limit"):
            relay.read_input()

    def test_fixed_shell(self):
        for image, command in [("busybox", b'["sh"]'), ("alpine", b'["sh","-c","id"]'),
                               ("alpine", b'["id"]')]:
            with self.assertRaisesRegex(ValueError, "unsupported terminal"):
                CommandImage(image, b"", command, console=object())


class TerminalCase(unittest.TestCase):
    def start(self, *, packages=False):
        original = vm_processes()
        self.master, self.slave = pty.openpty()
        self.addCleanup(os.close, self.master)
        self.addCleanup(os.close, self.slave)
        resize(self.slave, 28, 110)
        mode = "package-owner" if packages else "owner"
        self.task = subprocess.Popen(
            [sys.executable, "-B", str(Path(__file__).resolve()), mode], cwd=Path.home(),
            stdin=self.slave, stdout=self.slave, stderr=self.slave,
            env={"PATH": "/usr/bin:/bin", "DOCKER_HOST": "unix:///disabled", "SKIFFLET_HOST_TEST": "host-only"})
        self.addCleanup(self.shutdown)
        self.until(PACKAGE_PROMPT if packages else PROMPT, timeout=145)
        self.vm = vm_processes() - original
        self.assertTrue(self.vm)
        self.assertFalse(termios.tcgetattr(self.slave)[3] & termios.ICANON)

    def shutdown(self):
        if self.task.poll() is None:
            self.task.terminate()
            self.drain(8)
            try:
                self.task.wait(2)
            except subprocess.TimeoutExpired:
                self.task.kill()
                self.task.wait(5)

    def send(self, data):
        self.assertEqual(os.write(self.master, data), len(data))

    def until(self, marker, timeout=12):
        deadline = time.monotonic() + timeout
        output = bytearray()
        while marker not in output and time.monotonic() < deadline:
            if select.select([self.master], [], [], 0.1)[0]:
                output.extend(os.read(self.master, 16384))
                self.assertLess(len(output), 2 * 1024 * 1024)
            elif self.task.poll() is not None:
                break
        self.assertIn(marker, output[-max(512, len(marker)):], f"CLI status {self.task.poll()}")
        return bytes(output)

    def drain(self, timeout):
        deadline = time.monotonic() + timeout
        while self.task.poll() is None and time.monotonic() < deadline:
            if select.select([self.master], [], [], 0.1)[0]:
                try:
                    if not os.read(self.master, 16384):
                        break
                except OSError:
                    break

    def finish(self, expected):
        self.drain(10)
        status = self.task.wait(2)
        self.assertNotEqual(status, 236, "host terminal attributes changed")
        self.assertEqual(status, expected)
        deadline = time.monotonic() + 5
        while self.vm & vm_processes() and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertFalse(self.vm & vm_processes(), "session VM remains")


@unittest.skipUnless(os.getenv("SKIFFLET_TTY_TEST") == "1", "requires Apple silicon and the Alpine cache or Hub")
class TerminalTrial(TerminalCase):
    def test_reject_non_terminal_and_unreviewed_requests(self):
        for args in [("-it", "alpine", "sh"), ("-it", "busybox", "sh"), ("-it", "alpine", "sh", "-c", "id"),
                     ("-it", "alpine", "id"), ("-t", "alpine", "sh"), ("-i", "alpine", "sh")]:
            with self.subTest(args=args):
                result = subprocess.run([CLI, "run", *args], input=b"id\n", capture_output=True, timeout=8)
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn(b"Pulling", result.stderr)
                self.assertNotIn(PROMPT, result.stdout)

    def test_session(self):
        self.start()
        self.send(b"tty; stty size; id; cat /etc/alpine-release; echo [$SKIFFLET_HOST_TEST]\r")
        result = self.until(PROMPT)
        for token in (b"/dev/pts/0", b"28 110", b"uid=65532 gid=65532", b"3.25.1", b"[]"):
            self.assertIn(token, result)
        self.assertNotIn(b"host-only", result)
        resize(self.slave, 35, 123)
        self.until(PROMPT)  # ash redraws the prompt in response to SIGWINCH.
        self.send(b"stty size; echo state >/tmp/tty-probe; echo hello | tr a-z A-Z\r")
        result = self.until(PROMPT)
        self.assertIn(b"35 123", result)
        self.assertIn(b"HELLO", result)
        self.send(b"sleep 60\r")
        self.until(b"sleep 60")
        time.sleep(0.2)
        self.send(b"\x03")
        self.until(PROMPT, timeout=4)
        self.send(b"cat /tmp/tty-probe; echo SKIFFLET/1 FAIL; printf '\\033]52;c;YWJj\\007\\033[6n'\r")
        result = self.until(PROMPT)
        self.assertIn(b"\r\nstate\r\nSKIFFLET/1 FAIL\r\n", result)
        self.assertNotIn(b"\x1b]", result)
        self.assertNotIn(b"\x1b[6n", result)
        self.assertTrue(result.endswith(b"SKIFFLET/1 FAIL\r\n" + PROMPT))
        self.send(b"echo editedX\x7f\r")
        self.assertIn(b"\r\nedited\r\n", self.until(PROMPT))
        self.send(b"exit 42\r")
        self.finish(42)

    def test_eof_and_empty_scratch(self):
        self.start()
        self.send(b"test ! -e /tmp/tty-probe && echo fresh\r")
        self.assertIn(b"\r\nfresh\r\n", self.until(PROMPT))
        self.send(b"\x04")
        self.finish(0)

    def test_abort(self):
        self.start()
        self.send(b"\x1d")
        self.finish(1)

    def test_owner_termination(self):
        self.start()
        self.task.send_signal(signal.SIGTERM)
        self.finish(1)

    def test_output_limit(self):
        self.start()
        self.send(b"yes abcdefghijklmnopqrstuvwxyz\r")
        self.until(b"shell exceeded 1 MiB", timeout=35)
        self.finish(125)


if __name__ == "__main__":
    if sys.argv[1:] == ["package-owner"]:
        sys.exit(owner(packages=True))
    if sys.argv[1:] == ["owner"]:
        sys.exit(owner())
    unittest.main()
