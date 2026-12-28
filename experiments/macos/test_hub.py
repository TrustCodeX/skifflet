"""Offline admission tests, plus an opt-in public registry and VM test."""
from pathlib import Path
import io
import json
import os
import shutil
import subprocess
import tarfile
import tempfile
import unittest

import hub


def layer(*entries):
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w") as out:
        for name, kind in entries:
            item = tarfile.TarInfo(name)
            item.type = kind
            item.mode = 0o755
            if kind == tarfile.REGTYPE:
                item.size = 5200
                out.addfile(item, io.BytesIO(bytes(item.size)))
            else:
                out.addfile(item)
    return data.getvalue()


class Admission(unittest.TestCase):
    def test_reject_unreviewed_archive_members(self):
        regular = ("hello", tarfile.REGTYPE)
        for entries in [(), (regular, regular), (("../hello", tarfile.REGTYPE),),
                        (("/hello", tarfile.REGTYPE),), (("hello", tarfile.SYMTYPE),),
                        (("hello", tarfile.LNKTYPE),), (("hello", tarfile.CHRTYPE),)]:
            with self.subTest(entries=entries), self.assertRaises(ValueError):
                hub.payload(layer(*entries))
        with self.assertRaisesRegex(ValueError, "unexpected binary"):
            hub.payload(layer(regular))

    def test_wrong_platform_or_application(self):
        config = dict(os="linux", architecture="arm64", variant="v8", config={
            "Cmd": ["/hello"], "WorkingDir": "/",
            "Env": ["PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"]})
        hub.configuration(config)
        for change in ({"os": "windows"}, {"architecture": "amd64"}, {"variant": "v9"},
                       {"config": dict(config["config"], Cmd=["/hello", "extra"])},
                       {"config": dict(config["config"], Entrypoint=["/sh"])}):
            with self.assertRaises(ValueError):
                hub.configuration(dict(config, **change))

    def test_descriptor_and_size_checks(self):
        data = b"sample"
        desc = dict(digest="sha256:" + hub.digest(data), size=len(data),
                    mediaType="application/vnd.oci.image.config.v1+json")
        self.assertEqual(hub.blob(desc, "config.v1+json", data), data)
        for change in (dict(size=1), dict(mediaType="text/plain"), dict(digest="sha256:" + "0" * 64)):
            with self.assertRaises(ValueError):
                hub.blob(dict(desc, **change), "config.v1+json", data)
        for length in (0, 4767, 4768, 4769):
            with self.assertRaises(ValueError):
                hub.Image(bytes(length))

    def test_unexpected_journal_messages(self):
        image = object.__new__(hub.Image)
        for text in ("", "OK", "Hello from Docker!", "SKIFFLET/1 CLEAN 1"):
            with self.assertRaises(ValueError):
                image.verify_output(json.dumps({"MESSAGE": text}))


@unittest.skipUnless(os.getenv("SKIFFLET_HUB_TEST") == "1", "requires public Hub access and Apple silicon")
class RegistryTrial(unittest.TestCase):
    def test_cold_pull_cache_replay_and_drift(self):
        root = Path(__file__).resolve().parent / "target"
        with tempfile.TemporaryDirectory(dir=root) as tmp:
            session = Path(tmp)
            executable = session / "skifflet-mac"
            shutil.copy2(root / executable.name, executable)
            for name in ("Image", "guest.cpio.gz"):
                os.link(root / name, session / name)

            def invoke(*args):
                return subprocess.run([executable, "run", *args], text=True, capture_output=True,
                                      timeout=195, env={"PATH": "/usr/bin:/bin", "DOCKER_HOST": "unix:///disabled"})

            for args in [("busybox",), ("hello-world", "override"), ("hello-world:latest",)]:
                self.assertNotEqual(invoke(*args).returncode, 0)
            cache = session / f"hello-world-{hub.MANIFEST}.oci"
            self.assertFalse(cache.exists())
            for mode in ("Pulling docker.io/library/hello-world", "Using verified local image"):
                result = invoke("hello-world")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(mode, result.stdout)
                self.assertIn("Hello from Docker!", result.stdout)
                self.assertIn("cleanup verified", result.stdout)
                self.assertNotIn("SKIFFLET/1", result.stdout)
            data = cache.read_bytes()
            self.assertEqual(hub.digest(hub.Image(data).program), hub.EXECUTABLE)
            for offset in (0, 1027, 1619):
                altered = bytearray(data)
                altered[offset] ^= 1
                with self.assertRaises(ValueError):
                    hub.Image(bytes(altered))
                cache.write_bytes(altered)
                rejected = invoke("hello-world")
                self.assertNotEqual(rejected.returncode, 0)
                self.assertIn("digest mismatch", rejected.stderr)
                self.assertNotIn("Running /hello", rejected.stdout)


if __name__ == "__main__":
    unittest.main()
