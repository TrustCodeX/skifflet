"""Command admission tests and an opt-in end-to-end run on Apple silicon."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import unittest

import commands


def member(name, kind=tarfile.REGTYPE, link=""):
    entry = tarfile.TarInfo(name)
    entry.type = kind
    entry.linkname = link
    return entry


class Admission(unittest.TestCase):
    def test_archive_links_and_paths(self):
        regular = member("prog")
        alias = member("alias", tarfile.SYMTYPE, "/prog")
        hard = member("hard", tarfile.LNKTYPE, "prog")
        self.assertEqual(set(commands.inventory([alias, hard, regular])), {"prog", "hard", "alias"})
        for entries in (
            [member("/absolute")], [member("../escape")], [member("a/../escape")],
            [member(".wh.deleted")], [regular, regular], [member("dev", tarfile.SYMTYPE, "prog")],
            [member("tmp", tarfile.DIRTYPE), member("tmp/input")], [member("missing/parent")],
            [alias, member("alias/child")], [member("unsafe", tarfile.SYMTYPE, "../outside")],
            [alias, member("hard", tarfile.LNKTYPE, "alias")], [hard], [member("device", tarfile.CHRTYPE)],
            [member("fifo", tarfile.FIFOTYPE)], [member(str(i)) for i in range(1025)],
        ):
            with self.subTest(first=entries[0].name), self.assertRaises(ValueError):
                commands.inventory(entries)

    def test_argv(self):
        args = ["/bin/sh", "-c", 'echo "$1"', "sh", "", "*", "α\nβ"]
        self.assertEqual(commands.arguments(json.dumps(args).encode()), args)
        for bad in ([], "id", [1], [""], ["./a"], ["/tmp/id"], ["/bin/.."], ["a\0b"],
                    ["id"] * 65, ["x" * 16384]):
            with self.assertRaises(ValueError):
                commands.arguments(json.dumps(bad).encode())

    def test_policy(self):
        names = set()
        for rule in commands.POLICY["syscalls"]:
            if rule["action"] == "SCMP_ACT_ALLOW":
                names.update(rule["names"])
                if "clone" in rule["names"]:
                    arg, = rule["args"]
                    self.assertEqual((arg["index"], arg["op"]), (0, "SCMP_CMP_EQ"))
                    self.assertIn(arg["value"], (17, 16657, 18874385))
        self.assertFalse(names & {"mount", "unshare", "clone3", "socket", "mknodat", "setns", "ptrace"})

    def test_results_and_integrity(self):
        self.assertEqual(commands.outcome(("exit-code", "exited", "42")), ("exit", 42))
        self.assertEqual(commands.outcome(("signal", "killed", "KILL")), ("signal", 137))
        for bad in (("exit-code", "exited", "0"), ("success", "exited", "42"), ("other", "", "")):
            with self.assertRaises(ValueError):
                commands.outcome(bad)
        for name in ("alpine", "busybox"):
            with self.assertRaisesRegex(ValueError, "image drift"):
                commands.layer(name, b"invalid")


@unittest.skipUnless(os.getenv("SKIFFLET_HUB_TEST") == "1", "requires Docker Hub and Apple silicon")
class CommandTrial(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parent / "target"
        tmp = tempfile.TemporaryDirectory(dir=root)
        self.addCleanup(tmp.cleanup)
        self.session = Path(tmp.name)
        self.cli = self.session / "skifflet-mac"
        shutil.copy2(root / self.cli.name, self.cli)
        for name in ("Image", "guest.cpio.gz"):
            os.link(root / name, self.session / name)

    def invoke(self, *args, code=0):
        result = subprocess.run([self.cli, "run", *args], capture_output=True, timeout=205,
                                env={"PATH": "/usr/bin:/bin", "DOCKER_HOST": "unix:///disabled"})
        self.assertEqual(result.returncode, code, result.stderr[:300])
        return result

    def test_reject_before_download(self):
        for args in (("alpine",), ("busybox", ""), ("alpine:latest", "id"), ("other", "sh"),
                     ("busybox", *(["id"] * 65)), ("alpine", "echo", "x" * 16384),
                     ("alpine", "/tmp/id"), ("busybox", "../id")):
            self.invoke(*args, code=1)
        self.assertFalse(list(self.session.glob("*.oci")))

    def test_alpine(self):
        cold = self.invoke("alpine", "cat", "/etc/alpine-release")
        self.assertIn(b"Pulling docker.io/library/alpine", cold.stderr)
        self.assertEqual(cold.stdout, b"3.25.1\n")
        replay = self.invoke("alpine", "/bin/sh", "-c",
                             'printf "SKIFFLET/1 FAIL\\n\\n%s" "$1"; printf "err" >&2; exit 42',
                             "sh", "$HOME * ; $(id) α", code=42)
        self.assertEqual(replay.stdout, "SKIFFLET/1 FAIL\n\n$HOME * ; $(id) α".encode())
        self.assertEqual(replay.stderr, b"err")
        self.assertEqual(self.invoke("alpine", "printf", "<%s>", "", "a b").stdout, b"<><a b>")
        self.assertIn(b"exceeded 6 seconds", self.invoke("alpine", "sleep", "15", code=124).stderr)
        cache, = self.session.glob("*.oci")
        data = bytearray(cache.read_bytes())
        data[-1] ^= 1
        cache.write_bytes(data)
        self.assertIn(b"digest mismatch", self.invoke("alpine", "id", code=1).stderr)

    def test_busybox(self):
        cold = self.invoke("busybox", "sh", "-c", "busybox | head -1; echo hello | tr a-z A-Z")
        self.assertIn(b"Pulling docker.io/library/busybox", cold.stderr)
        self.assertTrue(cold.stdout.startswith(b"BusyBox v1.38.0"))
        self.assertTrue(cold.stdout.endswith(b"HELLO\n"))
        replay = self.invoke("busybox", "sh", "-ec",
                             'test "$(id -u):$(id -g)" = 65532:65532; test -z "$DOCKER_HOST"; '
                             'echo ok >/tmp/probe; cat /tmp/probe; echo silent >/dev/null; '
                             'if touch /etc/probe 2>/dev/null || touch /dev/probe 2>/dev/null; then exit 1; fi')
        self.assertEqual((replay.stdout, replay.stderr), (b"ok\n", b""))
        self.invoke("busybox", "test", "!", "-e", "/tmp/probe")
        self.invoke("busybox", "no-such-command", code=127)
        exact = self.invoke("busybox", "head", "-c", "32768", "/dev/zero")
        self.assertEqual(exact.stdout, bytes(32768))
        overflow = self.invoke("busybox", "sh", "-c", "head -c 33000 /dev/zero >&2", code=125)
        self.assertEqual(overflow.stdout, b"")
        self.assertEqual(overflow.stderr[:32768], bytes(32768))
        self.assertIn(b"exceeded 32 KiB", overflow.stderr[32768:])
