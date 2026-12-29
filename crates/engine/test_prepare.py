"""Offline tests for the two-image preparation policy."""

import io
import json
import tarfile
import tempfile
import unittest
import urllib.error
from pathlib import Path, PurePosixPath
from unittest.mock import patch

import prepare as p


class Preparation(unittest.TestCase):
    def test_corrupt_blobs_and_wrong_length(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sha = p.digest(b"good")
            descriptor = {
                "size": 4,
                "mediaType": p.OCI + "config.v1+json",
                "digest": "sha256:" + sha,
            }
            read = p.source("alpine", root)
            for payload in (b"evil", b"good!", b"goo"):
                (root / sha).write_bytes(payload)
                with self.assertRaisesRegex(ValueError, "descriptor mismatch"):
                    read(descriptor, "config.v1+json")

    def test_platform_mismatch_before_layer(self):
        replies = iter(
            [
                {
                    "schemaVersion": 2,
                    "mediaType": p.OCI + "manifest.v1+json",
                    "config": {},
                },
                {"os": "linux", "architecture": "arm64"},
            ]
        )
        with self.assertRaisesRegex(ValueError, "platform"):
            p.image("alpine", p.PINS["alpine"], lambda *_: json.dumps(next(replies)))

    def test_redirect_discards_authorization(self):
        with patch.object(p.urllib.request, "build_opener") as factory:
            client = factory.return_value
            response = client.open.return_value.__enter__.return_value
            response.status = 200
            response.read.return_value = b"blob"
            redirect = urllib.error.HTTPError(
                "https://registry-1.docker.io/",
                307,
                "move",
                {"Location": "https://production.cloudfront.docker.com/example"},
                None,
            )
            client.open.side_effect = [redirect, client.open.return_value]
            self.assertEqual(
                p.get(
                    "https://registry-1.docker.io/", {"Authorization": "dummy"}, 4, True
                ),
                b"blob",
            )
            self.assertFalse(client.open.call_args.args[0].has_header("Authorization"))
            redirect.headers["Location"] = "https://example.invalid/blob"
            client.open.side_effect = [redirect]
            with self.assertRaisesRegex(ValueError, "unexpected blob host"):
                p.get("https://registry-1.docker.io/", {}, 4, True)

    def test_no_path_or_link_escape(self):
        self.assertEqual(
            p.link_target(PurePosixPath("usr/bin/cat"), "/bin/busybox"),
            "../../bin/busybox",
        )
        with self.assertRaises(ValueError):
            p.link_target(PurePosixPath("lib/loader"), "../../host")

    def test_unsafe_members_rejected_before_writes(self):
        for members in (
            [("../outside", tarfile.REGTYPE)],
            [("/absolute", tarfile.REGTYPE)],
            [("x", tarfile.LNKTYPE)],
            [("x", tarfile.CHRTYPE)],
            [(".wh.deleted", tarfile.REGTYPE)],
            [("x", tarfile.REGTYPE), ("x", tarfile.REGTYPE)],
            [("x", tarfile.SYMTYPE), ("x/child", tarfile.REGTYPE)],
        ):
            buf = io.BytesIO()
            with tarfile.open(fileobj=buf, mode="w") as archive:
                for name, kind in members:
                    entry = tarfile.TarInfo(name)
                    entry.type = kind
                    archive.addfile(entry)
            with tempfile.TemporaryDirectory() as tmp, self.subTest(members=members):
                with self.assertRaises(ValueError):
                    p.unpack(buf.getvalue(), Path(tmp))
                self.assertFalse(list(Path(tmp).iterdir()))


if __name__ == "__main__":
    unittest.main()
