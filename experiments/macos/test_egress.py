"""Exercise the two admission boundaries and an opt-in real apk installation."""
import os
import socket
import subprocess
import unittest
from unittest.mock import patch

import egress
from test_terminal import CLI, PACKAGE_PROMPT, PROMPT, TerminalCase

BASE = b"/v3.25/main/aarch64/"


class Admission(unittest.TestCase):
    def test_reviewed_paths(self):
        for name in (b"APKINDEX.tar.gz", b"Packages.adb", b"curl-8.24.0-r0.apk", b"c-ares-1.34.9-r0.apk"):
            path = BASE + name
            self.assertEqual(egress.request(b"GET " + path + b" HTTP/1.1"), path)

    def test_bad_requests(self):
        for request in (b"CONNECT example.com:443 HTTP/1.1", b"POST /example HTTP/1.1",
                        b"GET /example HTTP/1.1\r\nContent-Length: 1",
                        b"GET /example HTTP/1.1\r\nTransfer-Encoding: chunked",
                        b"GET /example HTTP/1.1\r\nUpgrade: websocket"):
            with self.assertRaises(ValueError):
                egress.request(request)
        for path in (b"http://example.com/", b"//localhost/", b"/example?x", BASE + b"../Packages.adb",
                     BASE + b"%2f", BASE + b"curl-8.24.0-r0.apk?x", BASE + b"bash-5.3-r0.apk",
                     BASE + b"x" * 160, b"/v3.25/community/aarch64/Packages.adb"):
            with self.assertRaises(ValueError):
                egress.request(b"GET " + path + b" HTTP/1.1")

    def test_headers_never_leave_guest(self):
        left, right = socket.socketpair()
        with left, right, patch.object(egress, "fetch", return_value=b"page") as fetch:
            left.sendall(b"GET /example HTTP/1.1\r\nHost: localhost\r\nCookie: test=value\r\n\r\n")
            egress.serve(right)
            fetch.assert_called_once_with(b"/example")
            self.assertIn(b"200 OK", left.recv(1024))

    def test_denied_before_fetch(self):
        left, right = socket.socketpair()
        with left, right, patch.object(egress, "fetch") as fetch:
            left.sendall(b"GET /other HTTP/1.1\r\n\r\n")
            egress.serve(right)
            fetch.assert_not_called()
            self.assertIn(b"403 Forbidden", left.recv(1024))


@unittest.skipUnless(os.getenv("SKIFFLET_EGRESS_TEST") == "1", "requires Apple silicon and public HTTPS")
class PackageTrial(TerminalCase):
    def test_01_install_and_fetch(self):
        self.start(packages=True)
        self.send(b"id -u; command -v curl || echo absent; grep -E 'CapEff|NoNewPrivs' /proc/self/status\r")
        output = self.until(PACKAGE_PROMPT)
        self.assertIn(b"\r\n0\r\nabsent\r\n", output)
        self.assertIn(b"CapEff:\t0000000000000000", output)
        self.assertIn(b"NoNewPrivs:\t1", output)
        self.send(b"apk add curl; echo apk=$?\r")
        output = self.until(PACKAGE_PROMPT, timeout=190)
        self.assertIn(b"Installing curl (", output)
        self.assertIn(b"apk=0\r\n", output)
        self.assertNotIn(b"ERROR:", output)
        self.send(b"apk info -e curl; curl --version | head -1\r")
        self.assertIn(b"\r\ncurl\r\ncurl ", self.until(PACKAGE_PROMPT))
        self.send(b"curl -fsS http://127.0.0.1:18080/example | grep -o 'Example Domain' | head -1\r")
        self.assertIn(b"\r\nExample Domain\r\n", self.until(PACKAGE_PROMPT, timeout=28))
        self.send(b"curl -s -o /dev/null -w '%{http_code}\\n' http://127.0.0.1:18080/other\r")
        self.assertIn(b"\r\n403\r\n", self.until(PACKAGE_PROMPT))
        self.send(b"curl -s --max-time 2 https://192.0.2.1/; echo direct=$?\r")
        self.assertIn(b"direct=7\r\n", self.until(PACKAGE_PROMPT))
        self.send(b"exit 42\r")
        self.finish(42)

    def test_02_new_guest_is_clean(self):
        self.start(packages=True)
        self.send(b"command -v curl || echo clean\r")
        self.assertIn(b"\r\nclean\r\n", self.until(PACKAGE_PROMPT))
        self.send(b"\x04")
        self.finish(0)

    def test_03_original_shell_is_offline(self):
        self.start()
        self.send(b"id -u; touch /etc/test || echo denied; wget -qO- http://127.0.0.1:18080/example || echo offline\r")
        output = self.until(PROMPT)
        self.assertIn(b"\r\n65532\r\n", output)
        self.assertIn(b"\r\ndenied\r\n", output)
        self.assertIn(b"\r\noffline\r\n", output)
        self.send(b"exit\r")
        self.finish(0)

    def test_reject_other_profiles(self):
        for args in (["--network=host", "-it", "alpine", "sh"], ["--network=alpine", "alpine", "id"],
                     ["--network=alpine", "-it", "busybox", "sh"], ["--network=alpine", "-it", "alpine", "id"]):
            result = subprocess.run([CLI, "run", *args], input=b"", capture_output=True, timeout=5)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b"supported interactive command", result.stderr)
